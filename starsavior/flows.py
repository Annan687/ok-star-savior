"""Daily order transcribed from the user's completed demonstration.

Every spending operation requires the expected page, live availability and a
bounded amount. Unknown layouts stop the run and produce a review report.
"""
import re
import time

from .engine import Engine, GUILD_SHOP_CLOSE_AREA, PASS_CATEGORIES, PURCHASE_TITLE_AREA, SPECIAL_PASS, SUPPORT_PASSES
from .events import EventFlows
from .activity import CURRENT_EVENT_KIND
from .checkin import (calendar_footer, calendar_page, december_checkin_rewards,
                      december_checkin_tabs, december_selected_checkin)
from .policy import FARM, TIMED, NeedsReview, is_free, exact_challenge, fraction
from .vision import norm, Text, View, FULL, TOP, BOTTOM, CENTER, RIGHT, LEFT


CORRIDOR_CHALLENGE_AREA = (.79, .895, .92, .953)
TITLE_BRAND_AREA = (.25, .5, .75, .87)
TITLE_START_AREA = (.25, .75, .75, .94)


class DailyFlows(EventFlows, Engine):
    LOGIN_WAIT_SECONDS = 180
    # prepare_game and the selected login step use the same flow per run.
    _login_submitted = False

    @staticmethod
    def boot_phase(v):
        if DailyFlows.title_start_button(v) is not None:
            return None
        if v.has("STARSAVIOR", "星之救援者", area=(.25, .3, .75, .65), contains=False):
            return "等待遊戲 Logo 結束"
        if (v.has("完整性檢查", area=(.75, 0, .98, .16), contains=False)
                and (v.has("VERSION", area=(0, .88, .3, 1))
                     or v.has("正在下載", "正在載入", area=(.6, .8, 1, 1)))):
            return "等待遊戲載入資料"
        if v.has("STARSAVIOR", "星之救援者", area=(.25, .65, .75, .87), contains=False):
            return "等待 Touch to Start"
        # A newly created game window can be black even with a Steam overlay
        # in its corner. Wait only; never click black frames to advance them.
        patch = v.crop((.2, .2, .8, .8))
        if patch.size and float((patch.max(axis=2) < 20).mean()) > .995:
            return "等待遊戲畫面出現"
        return None

    def prepare_game(self, claim_login=False):
        """Boot readiness is a prerequisite, independent of selected chores."""
        v = self.see()
        if self.login_notice_present(v):
            self.startup(claim_login=claim_login)
            return
        if self.is_lobby(v) or self.is_menu(v):
            return
        phase = self.boot_phase(v)
        title = self.title_start_button(v)
        login_popup = (v.has("LOGINBONUS", "登入獎勵", "勤紀錄") or calendar_page(v))
        if not phase and title is None and not login_popup:
            return  # Existing in-game pages retain their own navigation rules.
        deadline = time.monotonic() + 180
        previous = None
        while title is None and not login_popup:
            if time.monotonic() >= deadline:
                raise NeedsReview(f"遊戲啟動等待逾時（180 秒）：{phase}；未開始日課")
            if phase != previous:
                self.task.info_set("目前項目", phase)
                self.task.log_info(phase)
                previous = phase
            self.task.sleep(.5)
            v = self.see()
            if self.login_notice_present(v):
                self.startup(claim_login=claim_login)
                return
            # Ready navigation must win over wallpaper pixels or text.
            if self.is_lobby(v) or self.is_menu(v):
                return
            phase = self.boot_phase(v) or "等待登入入口"
            title = self.title_start_button(v)
            login_popup = (v.has("LOGINBONUS", "登入獎勵", "勤紀錄") or calendar_page(v))
        self.task.info_set("目前項目", "等待登入並進入大廳")
        self.startup(claim_login=claim_login)

    def startup(self, claim_login=True):
        visited = set()
        unknown_since = None
        handled_pages = 0
        # Loading polls do not consume the limit on actual popup operations.
        while handled_pages < 30:
            self.rewards()
            v = self.see()
            start = self.title_start_button(v)
            if start is not None:
                if not self._login_submitted:
                    self.click(start)
                    self._login_submitted = True
                    handled_pages += 1
                    unknown_since = time.monotonic()
                elif unknown_since is None:
                    unknown_since = time.monotonic()
                # A fade can expose the title again. Share the loading
                # budget with unknown frames until a real page is handled.
                self.wait_for_title_transition(unknown_since)
                continue
            animation_dialog = v.has("跳過動畫", "茶跳過動畫", area=(.12, .12, .5, .45), contains=False)
            if animation_dialog:
                confirm = self.animation_skip_confirmation(v)
                if confirm is not None:
                    self.click(confirm)
                    handled_pages += 1
                    unknown_since = None
                    continue
            notice = self.login_notice_present(v)
            if notice and self.close_monthly_expiry(v):
                handled_pages += 1
                unknown_since = None
                continue
            if not notice and not animation_dialog and (self.is_lobby(v) or self.is_menu(v)):
                return "已到大廳" + getattr(self, "_checkin_note", "")
            if v.has("LOGINBONUS", "登入獎勵", "勤紀錄"):
                handled_pages += 1
                unknown_since = None
                self.close_login_bonus()
            elif v.has("星穹傳送門") and v.has("全新首領登場"):
                handled_pages += 1
                unknown_since = None
                self.close((.86, .15, .96, .30))
            elif self.golden_checkin_page(v):
                handled_pages += 1
                unknown_since = None
                if claim_login:
                    self.claim_golden_checkin()
                else:
                    self.close_event_checkin()
            elif december_checkin_tabs(v):
                handled_pages += 1
                unknown_since = None
                if claim_login:
                    self.handle_december_checkin(defer_unknown=True)
                else:
                    self.close_event_checkin()
            elif calendar_footer(v) and calendar_page(v):
                # Never try a generic colored rectangle on an unknown layout.
                self.defer_calendar(claim_login)
                handled_pages += 1
                unknown_since = None
            elif calendar_page(v):
                handled_pages += 1
                unknown_since = None
                if not claim_login:
                    self.close_event_checkin()
                    continue
                highlights = v.outline_targets((.3, .22, .95, .90))
                highlights = [t for t in highlights if not v.has("COMPLETE", area=v.around(t, t.w/2, t.h/2))]
                if len(highlights) == 1:
                    self.click(highlights[0])
                    self.expect("REWARD", "點擊以繼續")
                    self.rewards()
                else:
                    # Do not close this calendar if another event remains red.
                    tabs = v.find("簽到", "紀念", area=LEFT, contains=True)
                    red = [t for t in tabs if self.red_mark(v, v.around(t, .10, .05))]
                    unvisited = [t for t in red if t.key not in visited]
                    if unvisited:
                        target = sorted(unvisited, key=lambda t: t.cy)[0]
                        visited.add(target.key)
                        self.click(target)
                    elif red or highlights or not tabs:
                        raise NeedsReview("活動簽到的可領亮框／分頁不明確")
                    else:
                        self.close_event_checkin()
            else:
                # Lobby wallpapers animate on entry. Intermediate frames can
                # contain text while the actual navigation is still hidden.
                now = time.monotonic()
                if unknown_since is None:
                    unknown_since = now
                if now-unknown_since >= self.LOGIN_WAIT_SECONDS:
                    raise NeedsReview(f"登入／大廳載入等待逾時（{self.LOGIN_WAIT_SECONDS} 秒），仍無法確認介面；請檢查遊戲載入或連線狀態")
                self.task.sleep(.5)
                continue
        raise NeedsReview("登入彈窗／進場仍未完成，未開始後續日課")

    def defer_calendar(self, claim_login=True):
        self.event_wait(lambda page: calendar_footer(page) and calendar_page(page),
                        "未確認簽到頁，未點擊關閉")
        self.close_event_checkin()
        if claim_login:
            self._checkin_note = "；簽到獎勵未確認，待手動補領"
            self.task.log_warning(self._checkin_note[1:])

    def handle_december_checkin(self, *, defer_unknown=False):
        def ready(page):
            tabs = december_checkin_tabs(page, self.reread_claim_button)
            active = december_selected_checkin(page, tabs)
            if active is None:
                return False
            red = [name for name, tab in tabs.items()
                   if self.red_mark(page, (.179, tab.cy-.10, .218, tab.cy-.063))]
            if active in red:
                slots = december_checkin_rewards(page, active)
                if not slots:
                    return False
                page.checkin_action = (active, slots[0], True)
            elif red:
                page.checkin_action = (red[0], tabs[red[0]], False)
            else:
                page.checkin_action = (active, None, False)
            return True

        def action_key(page):
            name, target, claim = page.checkin_action
            return (name, round(target.cx, 2), round(target.cy, 2), claim) if target else (name,)

        try:
            v = self.event_wait(ready, "活動簽到的分頁或可領獎勵尚未穩定",
                                stability_key=action_key)
        except NeedsReview:
            # Only defer before submitting. A failed confirmation must surface.
            if not defer_unknown:
                raise
            return self.defer_calendar()
        name, target, claim = v.checkin_action
        if target is None:
            self.close_event_checkin()
            return

        def active(page):
            return december_selected_checkin(page, december_checkin_tabs(page, self.reread_claim_button)) == name

        self.click(target)
        if claim:
            self.task.move_relative(.50, .85)
            self.rewards(require_reward=True, return_when=active)
            self.event_wait(lambda page: active(page) and target not in december_checkin_rewards(page, name),
                            "簽到獎勵已送出，但尚未確認該格更新；未再次領取")
        else:
            self.event_wait(active, "簽到分頁尚未切換；未重複點擊")

    @staticmethod
    def golden_checkin_page(v):
        return (v.has("甜苦交織！黃金甜點幻想曲簽到簿",
                      area=(.64, .47, .92, .55), contains=False)
                and v.has("簽到活動獎勵需親自領取", area=(.57, .80, .98, .86))
                and not v.has("REWARD", "確認", "取消", area=CENTER, contains=False))

    def golden_checkin_state(self, v):
        """Read the five observed borders, excluding gifts and day numerals."""
        if not self.golden_checkin_page(v):
            return None
        import cv2
        states = []
        for index in range(5):
            left = .591 + index*.075
            gold, dark = [], []
            for area in ((left, .657, left+.005, .74),
                         (left+.056, .657, left+.061, .74),
                         (left+.005, .742, left+.056, .747)):
                patch = v.crop(area)
                if not patch.size:
                    return None
                hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
                gold.append(float(((hsv[:, :, 0] > 10) & (hsv[:, :, 0] < 40)
                                   & (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 185)).mean()))
                dark.append(float(((hsv[:, :, 2] > 30) & (hsv[:, :, 2] < 165)).mean()))
            if min(gold) > .55:
                states.append(True)
            elif min(dark) > .85:
                states.append(False)
            else:
                return None
        return tuple(states)

    def claim_golden_checkin(self):
        def ready(v):
            v.golden_checkin = self.golden_checkin_state(v)
            return v.golden_checkin is not None

        v = self.event_wait(ready, "活動簽到獎勵外框尚未穩定",
                            stability_key=lambda v: v.golden_checkin)
        if any(v.golden_checkin):
            # Clicking one available card claims all accumulated rewards.
            index = v.golden_checkin.index(True)
            self.click(Text("活動簽到可領獎勵", .616+index*.075, .684, .01, .02))
            self.task.move_relative(.5, .85)
            self.rewards(require_reward=True, return_when=self.golden_checkin_page)
            self.event_wait(lambda page: self.golden_checkin_state(page) == (False,)*5,
                            "簽到已領獎，但金色可領外框尚未消失；未再次領取")
        self.close_event_checkin()

    def close_event_checkin(self):
        v = self.see()
        if not calendar_page(v):
            return
        # User-confirmed full-screen calendar corner, relative to the game
        # client (excluding its title bar). Artwork can hide the X contour.
        self.click(Text("活動簽到右上角關閉", .954, .061, .01, .02))
        absent = 0
        for _ in range(30):
            v = self.see()
            absent = 0 if calendar_page(v) else absent + 1
            if absent >= 3:
                return
            self.task.sleep(.4)
        raise NeedsReview("已點擊活動簽到右上角固定位置，但未確認關閉；未重複點擊")

    @staticmethod
    def login_notice_present(v):
        return v.has("通知", area=(.25, .30, .34, .37), contains=False)

    def monthly_expiry_cancel(self, v):
        if not self.login_notice_present(v):
            return None
        # The expired offer wraps onto two lines around the old reminder.
        area = (.259, .45, .736, .54)
        products = ("30天星光石補給商品", "30天意志力補給商品")

        def product_in(view, region):
            # Use complete product and renewal phrases, not OCR spellings of
            # the variable remaining-days sentence (剩餘/剩馀 often loses strokes).
            text = "".join(t.key for t in sorted(view.within(region), key=lambda t: (t.y, t.x)))
            found = [p for p in products if norm(p) in text]
            if len(found) != 1:
                return None
            if norm("是否前往購買商品以更新") in text and norm("期限") in text:
                return found[0]
            expired = norm(f"您購買的{found[0]}已到期")
            renew = norm("是否前往重新購買商品")
            if re.fullmatch(rf"{expired}!?{renew}\??", text):
                return found[0]
            return None

        product = product_in(v, area)
        if product is None:
            import cv2
            patch = cv2.resize(v.crop(area), None, fx=3, fy=3)
            local = View(patch, self.task.ocr(frame=patch, threshold=.9))
            product = product_in(local, FULL)
        if product is None:
            return None
        buttons = []
        for label, region in (("取消", (.407, .628, .448, .666)),
                              ("確認", (.556, .628, .587, .666))):
            hits = v.find(label, area=region, contains=False)
            if len(hits) > 1:
                raise NeedsReview("月卡到期通知按鈕不唯一，未點擊")
            token = hits[0] if hits else self.reread_claim_button(v, region, (label,))
            if token is None or not v.enabled(token):
                return None
            buttons.append(token)
        return product, buttons[0]

    def close_monthly_expiry(self, v):
        state = self.monthly_expiry_cancel(v)
        if state is None:
            return False
        product, _ = state
        stable = 0
        for _ in range(30):
            state = self.monthly_expiry_cancel(v)
            stable = stable + 1 if state and state[0] == product else 0
            if stable >= 3:
                self.click(state[1])
                break
            self.task.sleep(.4)
            v = self.see()
        else:
            raise NeedsReview("月卡到期通知未穩定，未取消")
        stable = 0
        for _ in range(30):
            v = self.see()
            other = self.monthly_expiry_cancel(v) if self.login_notice_present(v) else None
            changed = (other is not None and other[0] != product) or (
                not self.login_notice_present(v) and (self.is_lobby(v) or self.is_menu(v)
                or (v.has("LOGINBONUS", "登入獎勵", "勤紀錄") or calendar_page(v))))
            stable = stable + 1 if changed else 0
            if stable >= 3:
                return True
            self.task.sleep(.4)
        raise NeedsReview("月卡到期通知取消後未確認關閉，未重複點擊")

    def close_login_bonus(self):
        # This calendar uses a gray X (observed peak brightness 189), unlike
        # the bright close buttons elsewhere. Keep the lower threshold local.
        area = (.75, .01, .99, .14)
        previous, stable, absent = None, 0, 0
        submitted = False
        for _ in range(40):
            v = self.see()
            calendar = v.has("LOGINBONUS", "登入獎勵", "勤紀錄")
            if not calendar:
                stable, previous = 0, None
                absent += 1
                if absent >= 3:
                    return
            else:
                absent = 0
                if not submitted:
                    try:
                        token = v.close_icon(area, light_min=160)
                    except NeedsReview:
                        token = None
                    same = (token is not None and previous is not None
                            and abs(token.cx-previous.cx) < .003
                            and abs(token.cy-previous.cy) < .003)
                    stable = stable + 1 if same else (1 if token is not None else 0)
                    previous = token
                    if stable >= 3:
                        self.click(token)
                        submitted = True
            self.task.sleep(.4)
        if submitted:
            raise NeedsReview("登入獎勵關閉後畫面未更新；未重複點擊叉叉")
        raise NeedsReview("登入獎勵叉叉等待後仍不明確；未點擊")

    @staticmethod
    def title_start_button(v):
        if not v.has("STARSAVIOR", "星之救援者", area=TITLE_BRAND_AREA, contains=False):
            return None
        return v.one("TOUCHTOSTART", area=TITLE_START_AREA, required=False)

    def wait_for_title_transition(self, since=None):
        deadline = (time.monotonic() if since is None else since) + self.LOGIN_WAIT_SECONDS
        clear_frames = 0
        while time.monotonic() < deadline:
            v = self.see()
            if (not v.items
                    or v.has("STARSAVIOR", "星之救援者", area=TITLE_BRAND_AREA, contains=False)
                    or v.has("TOUCHTOSTART", area=TITLE_START_AREA, contains=False)):
                clear_frames = 0
            elif self.is_lobby(v) or self.is_menu(v):
                return
            else:
                clear_frames += 1
                if clear_frames >= 3:
                    return
            self.task.sleep(.5)
        raise NeedsReview(f"點擊 Touch to Start 後登入等待逾時（{self.LOGIN_WAIT_SECONDS} 秒），未重複送出登入，請檢查遊戲連線或登入狀態")

    @staticmethod
    def animation_skip_confirmation(v):
        # The star emblem can merge into the title as 茶 in the supplied image.
        if not (v.has("跳過動畫", "茶跳過動畫", area=(.12, .12, .5, .45), contains=False)
                and v.has("確定要跳過動畫嗎？", "確定要跳過動畫嗎",
                          area=CENTER, contains=False)):
            return None
        cancel = v.one("取消", area=(.2, .55, .5, .85), required=False)
        confirm = v.one("確認", area=(.5, .55, .8, .85), required=False)
        if (cancel is None or confirm is None or abs(cancel.cy-confirm.cy) > .04
                or not v.enabled(confirm)):
            return None
        return confirm

    @staticmethod
    def red_mark(v, area):
        import cv2
        patch = v.crop(area)
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        mask = (((hsv[:, :, 0] < 8) | (hsv[:, :, 0] > 172)) &
                (hsv[:, :, 1] > 150) & (hsv[:, :, 2] > 170))
        # A hint for navigation only. Never sufficient to authorize a purchase.
        return mask.mean() > .015

    def open_support(self, v):
        if not self.is_lobby(v):
            raise NeedsReview("支援金需從大廳開始")
        rate = [t for t in v.within((.85, .16, .99, .33)) if re.fullmatch(r"\d+%", t.key)]
        if len(rate) > 1:
            raise NeedsReview("支援金百分比入口有多個候選")
        # Small 0% text can be missed entirely. This fixed lobby card position
        # only opens the panel; its title and free price are checked afterwards.
        self.click(rate[0] if rate else Text("支援金入口", .925, .19, .035, .04))
        self.expect("NOA支援金", "緊急支援")

    def support_location(self):
        # Reward dismissal can return directly to the lobby; wait for transition.
        for _ in range(20):
            v = self.see()
            if v.has("消耗星光石", area=CENTER):
                return "dialog", v
            if v.has("NOA支援金", "緊急支援", area=CENTER):
                return "support", v
            if self.is_lobby(v):
                return "lobby", v
            self.task.sleep(.4)
        raise NeedsReview("支援金獎勵後未返回可辨識的支援金頁或大廳")

    def support(self):
        v = self.see()
        if self.is_menu(v):
            self.click(Text("大廳空白", .32, .5, .01, .01))
            v = self.see()
        # Resume a stopped run already inside the verified support panel.
        if not (v.has('NOA支援金', area=CENTER, contains=False)
                and v.has('緊急支援', area=BOTTOM, contains=False)):
            self.open_support(v)
        if self.tap("獲得獎勵", area=BOTTOM, optional=True, enabled=True):
            self.expect("點擊以繼續", "點擊以確認", "點擊已確認", "點擊以跳過", area=BOTTOM)
            self.rewards()
        location, v = self.support_location()
        if location == "lobby":
            self.open_support(v)
        elif location != "support":
            raise NeedsReview("領取支援金後出現非預期的緊急支援確認框")
        self.tap("緊急支援", area=BOTTOM)
        v = self.expect("消耗星光石", area=CENTER)
        cost = v.field("消耗星光石")
        claimed = is_free(cost.text)
        if claimed:
            self.tap("緊急支援", area=(.5, .60, .8, .88))
            self.expect("REWARD", "點擊以繼續")
            self.rewards()
        location, _ = self.support_location()
        if location == "dialog":
            self.tap("取消", area=CENTER)
            location, _ = self.support_location()
        if location == "support":
            self.close((.74, .18, .82, .32))
            location, _ = self.support_location()
        if location != "lobby":
            raise NeedsReview("支援金流程結束後未返回大廳")
        return "支援金已檢查；" + ("已領免費緊急支援" if claimed else "緊急支援已非免費，略過")

    def mail(self):
        v = self.see()
        if not self.is_lobby(v):
            raise NeedsReview("郵件入口需從大廳開始")
        # The envelope location was recorded from the demonstrated client area.
        # It only opens mail; the following title check precedes any claim.
        self.click(Text("信封", .915, .041, .01, .025))
        self.expect("信件", "沒有收到的信件")
        n = self.claim_all()
        v = self.see()
        if not v.has("沒有收到的信件"):
            raise NeedsReview("領信後未確認空信箱，請檢查剩餘郵件")
        self.close()
        for _ in range(10):
            if self.is_lobby(self.see()):
                return f"信箱已清空（領取 {n} 輪），已返回大廳"
            self.task.sleep(.4)
        raise NeedsReview("信箱已空，但關閉點擊後未返回大廳，背景輸入可能未生效")

    @staticmethod
    def friend_button(v, label, required=True):
        # The leading horizontal stroke can disappear in 900p OCR.
        # Limit the alias to its own footer button on the verified friend page.
        area = ((.65, .85, .79, .97) if label == "一鍵領取"
                else (.79, .85, .93, .97))
        hits = v.find(label, label[1:], area=area, contains=False)
        if len(hits) > 1:
            raise NeedsReview(f"好友{label}有多個候選，未點擊")
        return v.one(label, label[1:], area=area, required=required)

    def resolve_friend_button(self, v, label):
        if not (v.has("好友列表", area=LEFT, contains=False)
                and v.has("好友", area=(.07, .015, .38, .13), contains=False)
                and not v.has("REWARD", area=CENTER, contains=False)):
            return None
        # Both controls must be present, even when disabled. Missing OCR is
        # not evidence that today's claims or sends have finished.
        buttons = {}
        for name, area in (("一鍵領取", (.700, .883, .760, .932)),
                           ("一鍵發送", (.836, .883, .898, .932))):
            token = self.friend_button(v, name, required=False)
            if token is None:
                # Text-only footer crops exclude the handshake icons. Never
                # turn OCR errors such as 一键建领取 into accepted aliases.
                token = self.reread_claim_button(v, area, (name,))
            if token is None:
                return None
            buttons[name] = token
        return buttons[label]

    def claim_friend_points(self):
        def resolve(page):
            return self.resolve_friend_button(page, "一鍵領取")

        v, token = self.wait_claim_ready(resolve, "好友一鍵領取及完整頁面尚未穩定，未提交")
        if not v.enabled(token):
            return "一鍵領取目前不可用，略過"
        for count in range(1, 4):
            self.click(token)
            # A changing friend list is not evidence of a successful claim.
            # Only a dismissed reward permits another enabled-button click.
            v, token = self.wait_claim_ready(
                resolve, "好友一鍵領取後按鈕仍可用或狀態不明，未重複點擊",
                wait_for_disable_or_reward=True)
            if not v.enabled(token):
                return f"一鍵領取已完成 {count} 次"
        return "一鍵領取已完成 3 次，已達上限，仍可領取"

    def friends(self):
        v = self.see()
        if not v.has("好友列表", area=LEFT, contains=False):
            self.menu("好友")
        results = [self.claim_friend_points()]

        def resolve_send(page):
            return self.resolve_friend_button(page, "一鍵發送")

        v, token = self.wait_claim_ready(resolve_send, "好友一鍵發送及完整頁面尚未穩定，未提交")
        if v.enabled(token):
            self.click(token)

            def completed(page):
                button = resolve_send(page)
                return button if button is not None and not page.enabled(button) else None

            self.wait_claim_ready(completed, "好友一鍵發送後按鈕仍可用或狀態不明，未重複點擊")
            results.append("一鍵發送已完成")
        else:
            results.append("一鍵發送目前不可用，略過")
        self.close()
        for _ in range(10):
            v = self.see()
            if self.is_lobby(v) or self.is_menu(v):
                return "；".join(results)
            self.task.sleep(.4)
        raise NeedsReview("好友點數處理後未返回大廳或選單")

    def free_card(self, name=None):
        v = self.see()
        hits = (v.find(name, area=(.17, .20, .98, .99), contains=True) if name else
                v.find("免費", "FREE", area=(.49, .20, .98, .99)))
        candidates = []
        for t in hits:
            area = v.around(t, .10, .16)
            if v.has("SOLDOUT", "0/1", area=area):
                continue
            if v.has("免費", "FREE", area=area):
                candidates.append(t)
        if not candidates:
            return False
        if len(candidates) != 1:
            raise NeedsReview(f"免費商品 {name} 不只一個候選")
        self.click(candidates[0])
        self.free_purchase()
        return True

    def open_special_free_tab(self):
        # Limited-time sub-tabs can disappear while the left category remains.
        # Require a continuously loaded shop before skipping. Other promotion
        # names scroll, so their OCR strings cannot be a stability signature.
        area = (.17, .08, .96, .20)
        stable = 0
        for _ in range(12):
            v = self.see()
            shop = (v.has("付費商店", area=TOP, contains=False)
                    and v.has("普通禮包", area=LEFT, contains=False)
                    and v.has("特別販售禮包", area=LEFT, contains=False))
            if shop and v.find("特別販售禮包", area=area, contains=False):
                target = v.one("特別販售禮包", area=area)
                self.click(target)
                self.expect("每個帳號購買", "每个账号购买", "每日購買", "SOLDOUT",
                            area=(.17, .20, .98, .99))
                return True
            tabs = tuple(t.key for t in v.within(area) if len(t.key) >= 3)
            loaded = shop and tabs and v.has("每個帳號購買", "每个账号购买", area=(.17, .20, .98, .99))
            stable = stable + 1 if loaded else 0
            self.task.sleep(.4)
        if stable >= 3:
            self.task.log_info("特別販售禮包的限時分頁目前未出現，繼續檢查普通免費禮包")
            return False
        raise NeedsReview("特別禮包分頁或商品尚未辨識完整，未判定為無免費商品")

    def open_special_category(self):
        # Enter the permanent category first. Its three tabs and product limit
        # distinguish a removed promotion from an incompletely loaded shop.
        self.tap("普通禮包", area=LEFT)
        area = (.015, .12, .16, .97)
        previous, stable = None, 0
        for _ in range(20):
            v = self.see()
            loaded = (v.has("付費商店", area=TOP, contains=False)
                      and len(v.find("普通禮包", area=area, contains=False)) == 1
                      and all(v.has(f"{p}禮包", area=(.17, .08, .96, .20), contains=False)
                              for p in ("每日", "每週", "每月"))
                      and v.has("每日購買", "每週購買", "每月購買", area=(.17, .20, .98, .99)))
            target = None
            if loaded:
                target = v.one("特別販售禮包", area=area, required=False)
                if target is None:
                    target = self.reread_claim_button(v, area, ("特別販售禮包",))
            state = (target is not None) if loaded else None
            stable = stable + 1 if state is not None and state == previous else (1 if state is not None else 0)
            previous = state
            if state is True and stable >= 3:
                self.click(target)
                return True
            if state is False and stable >= 5:
                self.task.log_info("特別販售禮包分類已下架；繼續普通免費禮包")
                return False
            self.task.sleep(.4)
        raise NeedsReview("付費商店分類尚未穩定，未判定限時禮包已下架")

    def special_free_prices(self, v):
        """Read card footers, not promotional badges or scrolling names."""
        if not (v.has("付費商店", area=TOP, contains=False)
                and v.has("特別販售禮包", area=(.17, .08, .96, .20), contains=False)
                and not v.has("購買商品", area=CENTER, contains=False)):
            return None
        limits = v.find("每個帳號購買", "每个账号购买", "每日購買", "每週購買", "每月購買",
                        area=(.17, .20, .98, .87), contains=True)
        if not limits:
            return None
        candidates, states = [], []
        # The second row is centered around .85. Rounding its OCR boxes
        # split one row in two and changed the order from frame to frame.
        rows = []
        for limit in sorted(limits, key=lambda t: t.cy):
            if not rows or limit.cy - rows[-1][0].cy > .04:
                rows.append([])
            rows[-1].append(limit)
        for limit in (token for row in rows for token in sorted(row, key=lambda t: t.cx)):
            # Observed 900p cards: price is below the purchase limit and name.
            # Follow each card's position, including the leftmost column.
            area = (limit.cx-.065, limit.cy+.065, limit.cx+.065, min(.99, limit.cy+.125))
            card = (limit.cx-.065, max(.20, limit.cy-.26), limit.cx+.065, area[3])
            key = (limit.cx, limit.cy)
            if v.has("SOLDOUT", area=card, contains=False) or re.search(norm("購買") + r"0/\d", limit.key):
                states.append((key, "sold"))
                continue
            prices = v.find("免費", "FREE", area=area, contains=False)
            paid = [t for t in v.within(area) if re.fullmatch(r"(?:US|NT|HK)?\$[\d,.]+", t.key)]
            if not prices and not paid:
                recovered = self.reread_claim_button(v, area, ("免費", "FREE", "SOLDOUT"))
                if recovered is not None:
                    if recovered.key == "SOLDOUT":
                        states.append((key, "sold"))
                        continue
                    prices = [recovered]
            if len(prices) + len(paid) != 1:
                return None  # Missing/ambiguous price is not proof of no free gift.
            if prices:
                candidates.append((key, prices[0]))
            states.append((key, "free" if prices else "paid"))
        return tuple(states), candidates

    def claim_special_free_cards(self):
        # Small OCR shifts across a rounding boundary must neither restart
        # the stability check nor turn a submitted card into a new target.
        def same_slot(a, b):
            return abs(a[0] - b[0]) < .02 and abs(a[1] - b[1]) < .02

        claimed = set()
        for _ in range(11):
            previous, stable = None, 0
            for _ in range(30):
                result = self.special_free_prices(self.see())
                signature, candidates = result if result is not None else (None, [])
                if (signature and previous and len(signature) == len(previous)
                        and all(state == old_state and same_slot(key, old_key)
                                for (key, state), (old_key, old_state) in zip(signature, previous))):
                    stable += 1
                else:
                    previous, stable = signature, int(bool(signature))
                # Wait for the claimed card to settle; never submit it twice.
                pending = any(same_slot(key, old) for key, _ in candidates for old in claimed)
                if signature is not None and not pending and stable >= (3 if candidates else 5):
                    break
                self.task.sleep(.4)
            else:
                raise NeedsReview("特別禮包價格或領取結果尚未穩定，未重複購買")
            if not candidates:
                return len(claimed)
            if len(claimed) >= 10:
                raise NeedsReview("特別免費禮包超過本輪上限，請檢查商品列表")
            key, price = candidates[0]
            # The observed footer did not open the modal reliably; the body of
            # that same verified card does. Position follows its free price.
            self.click(Text("免費禮包卡片", price.cx-.005, price.cy-.185, .01, .01))
            self.free_purchase()  # Independently checks the modal's total price.
            claimed.add(key)
        raise NeedsReview("特別免費禮包尚未確認領取完成")

    def paid_shop(self):
        self.menu("付費商店")
        special = self.open_special_category() and self.open_special_free_tab()
        n = self.claim_special_free_cards() if special else 0
        self.tap("普通禮包", area=LEFT)
        for period in ("每日", "每週", "每月"):
            self.tap(f"{period}禮包", area=(.17, .08, .96, .20))
            self.expect(f"{period}購買", area=(.17, .20, .98, .99))
            n += int(self.free_card(f"{period}免費禮包"))
        detail = "已檢查特別、每日、每週與每月免費禮包" if special else "特別限時分頁未出現或分類已下架；已檢查每日、每週與每月免費禮包"
        return f"{detail}，領取 {n} 個"

    def apocalypse_max_button(self, v):
        if not self.purchase_quantity_dialog(v):
            return None
        hits = v.find("MAX", area=(.566, .58, .645, .66), contains=False)
        if len(hits) > 1:
            raise NeedsReview("五折商品 MAX 有多個候選，未點擊")
        if hits:
            return hits[0]
        # Full-frame OCR may merge the adjacent plus into '+ MAX'. Re-read
        # only the observed MAX label; do not click the merged token's center.
        title = v.one("購買商品", area=PURCHASE_TITLE_AREA)
        area = (.572, .611, .607, .656) if title.cy < .235 else (.606, .582, .644, .622)
        return self.reread_claim_button(v, area, ("MAX",))

    def tap_apocalypse_max(self):
        def ready(v):
            v.purchase_max = self.apocalypse_max_button(v)
            return v.purchase_max is not None

        v = self.event_wait(ready, "購買商品頁的 MAX 尚未辨識完整；未購買",
                            stability_key=lambda v: (round(v.purchase_max.cx, 2),
                                                      round(v.purchase_max.cy, 2)))
        self.click(v.purchase_max)

    @staticmethod
    def apocalypse_report_page(v):
        tab = v.one("觀測報告書", area=(.59, .10, .72, .20), required=False)
        return (tab is not None and v.enabled(tab)
                and v.has("啟示錄商店", area=(.10, .02, .26, .10), contains=False)
                and v.has("標準觀測紀錄", area=(.49, .10, .60, .20), contains=False)
                and not v.has("購買商品", "REWARD", area=CENTER, contains=False))

    @staticmethod
    def apocalypse_discounts_sold_out(v):
        # After MAX purchases, the two daily discounts move to the last row.
        # Full-frame OCR can clip the final T from the diagonal sold-out badge.
        left = v.find("SOLDOUT", "SOLDOU", area=(.52, .23, .59, .92), contains=False)
        right = v.find("SOLDOUT", "SOLDOU", area=(.64, .23, .71, .92), contains=False)
        return len(left) == len(right) == 1 and abs(left[0].cy - right[0].cy) < .025

    def apocalypse_discount_overview(self):
        page = self.event_wait(self.apocalypse_report_page, "觀測報告書分頁尚未載入")
        if page.has("SALE50%", area=(.49, .20, .98, .68), contains=False):
            return True
        # A missing badge on the first screen is inconclusive. Scroll only
        # to confirm the two sold-out cards, never to buy a regular product.
        for _ in range(4):
            if self.apocalypse_discounts_sold_out(page):
                return False
            self.task.scroll_relative(.85, .73, -4)
            self.task.sleep(.6)
            page = self.event_wait(self.apocalypse_report_page, "觀測報告書分頁尚未穩定")
        if self.apocalypse_discounts_sold_out(page):
            return False
        raise NeedsReview("未辨識到五折商品，也未確認兩張售完卡片")

    def apocalypse(self):
        self.menu("啟示錄商店")
        self.tap("每日商品", area=LEFT)
        self.expect("每日購買", area=(.49, .20, .98, .99))
        self.free_card()
        self.tap("觀測紀錄", area=LEFT)
        self.tap("觀測報告書", area=(.3, .06, .98, .28))
        if not self.apocalypse_discount_overview():
            return "每日免費商品已檢查，兩項五折商品已售完"
        visited = set()
        for _ in range(3):
            v = self.see()
            candidates = []
            for token in v.find("SALE50%", area=(.49, .20, .98, .9)):
                if (round(token.cx, 1), round(token.cy, 1)) in visited:
                    continue
                area = (token.cx-.082, token.cy-.02, token.cx+.027, min(.99, token.cy+.29))
                if not v.has("SOLDOUT", "0/3", area=area):
                    candidates.append(token)
            if not candidates:
                break
            if len(candidates) > 2:
                raise NeedsReview("觀測報告書五折商品超過預期兩項")
            badge = sorted(candidates, key=lambda t: (round(t.cy, 1), t.cx))[0]
            visited.add((round(badge.cx, 1), round(badge.cy, 1)))
            self.click(Text("五折商品", badge.cx-.032, badge.cy+.16, .01, .01))
            v = self.expect("購買商品", area=CENTER)
            remaining = v.count(3, area=CENTER)[1][0]
            if remaining == 0:
                self.close_purchase_quantity_dialog()
                continue
            v.one("1", area=(.45, .56, .55, .66))
            unit_text = v.field("總購買價格").text.replace(",", "").strip()
            if not unit_text.isdigit() or int(unit_text) <= 0:
                raise NeedsReview("五折商品單次價格未辨識")
            unit = int(unit_text)
            self.tap_apocalypse_max()
            v = self.see()
            price = v.field("總購買價格")
            total = re.sub(r"[, ]", "", price.text)
            if total != str(unit*remaining):
                raise NeedsReview("MAX 總價不符五折剩餘限購")
            # Both the exact discounted card and the MAX total were checked.
            self.tap("購買", area=(.3, .60, .8, .9), enabled=True)
            self.expect("REWARD", "點擊以繼續")
            self.rewards()
        return "每日免費商品與兩項五折商品已檢查"

    def exploration_overview(self):
        self.plaza("探索委託")
        v = self.see()
        # Detail pages keep the same title as the three-card overview.
        if (v.has("城市巡邏", "據點調查", "遺跡探索", area=(.07, .50, .28, .80))
                and v.has("掃蕩戰鬥", area=BOTTOM)):
            self.click(Text("返回探索委託列表", .038, .055, .01, .01))
        for name in ("城市巡邏", "據點調查", "遺跡探索"):
            self.expect(name, area=(.54, .25, .85, .86))

    def exploration(self):
        self.exploration_overview()
        # A missed/late label must not silently consume today's tickets via
        # the retired per-stage route. Wait and re-read the observed bulk UI.
        return self.exploration_bulk()

    def exploration_bulk_button(self, v, area):
        candidates = v.find("一鍵掃蕩", area=area, contains=False)
        if len(candidates) > 1:
            raise NeedsReview("探索一鍵掃蕩按鈕有多個候選，未提交")
        return candidates[0] if candidates else self.reread_claim_button(v, area, ("一鍵掃蕩",))

    def exploration_overview_button(self, v):
        if not (v.has("探索委託", area=(.07, .015, .38, .13), contains=False)
                and all(len(v.find(stage, area=(.54, .25, .85, .78), contains=False)) == 1
                        for stage in ("城市巡邏", "據點調查", "遺跡探索"))):
            return None
        return self.exploration_bulk_button(v, (.77, .77, .98, .86))

    def exploration_confirm_button(self, v):
        # Identify the exploration modal independently of ticket/count OCR.
        if not (v.has("一鍵掃蕩", area=(.27, .24, .37, .31), contains=False)
                and v.has("以下探索委託將一併掃蕩", area=(.41, .35, .59, .40))):
            return None
        for stage, x0, x1 in (("城市巡邏", .34, .44), ("據點調查", .45, .55),
                              ("遺跡探索", .56, .66)):
            labels = [t for t in v.within((x0, .54, x1, .60)) if self.stage_label(t, stage)]
            if len(labels) != 1:
                return None
        return self.exploration_bulk_button(v, (.42, .68, .58, .75))

    def exploration_bulk_settled(self, v):
        button = self.exploration_overview_button(v)
        return button is not None and not v.enabled(button)

    def exploration_bulk(self):
        v, button = self.wait_claim_ready(
            self.exploration_overview_button,
            "探索一鍵掃蕩：列表或按鈕未穩定辨識，未提交")
        if not v.enabled(button):
            return "探索一鍵掃蕩已無可掃蕩項目（按鈕穩定停用）"
        self.click(button)
        v, button = self.wait_claim_ready(
            self.exploration_confirm_button,
            "探索一鍵掃蕩：確認框或按鈕未穩定辨識，未提交")
        if not v.enabled(button):
            raise NeedsReview("探索一鍵掃蕩：確認按鈕停用，未提交")
        self.save("探索一鍵掃蕩確認：確認框與可用按鈕已穩定")
        self.click(button)
        # rewards requires a real reward dismissal, then five consecutive
        # settled overview frames. Missing labels never count as disabled.
        self.rewards(require_reward=True, return_when=self.exploration_bulk_settled)
        self.save("探索一鍵掃蕩完成：獎勵已關閉，一鍵掃蕩按鈕穩定停用")
        return "一鍵掃蕩完成：已領取獎勵並確認無可掃蕩項目"

    def stamina(self):
        target = self.task.config["體力刷關"]
        if target == "不消耗體力":
            return "設定為不消耗體力"
        category, stage = FARM[target]
        self.plaza(category)
        v = self.see()
        if not v.one(stage, area=(.07, .50, .28, .80), required=False):
            v = self.expect(stage, area=(.54, .25, .85, .86))
            self.click(v.one(stage, area=(.54, .25, .85, .86)))
        v = self.expect(stage, area=(.07, .50, .28, .80), seconds=15)
        if category == "探索委託":
            tickets = v.count(3, area=TOP)[1][0]
            if tickets:
                raise NeedsReview("探索免費券尚未用完，請先執行每日探索")
        return self.sweep(stage, resource="stamina")

    def cube(self):
        self.plaza("帕萊斯立方")
        for completed in range(4):
            _, (enabled, button) = self.wait_cube_ready()
            if not enabled:
                return "自動協議完成" if completed else "自動協議已停用，無可執行次數"
            if completed == 3:
                raise NeedsReview("帕萊斯立方自動協議已達3次上限，按鈕仍可用，未再提交")
            self.task.log_info(f"帕萊斯立方：自動協議可用，執行第 {completed + 1}/3 次")
            self.click(button)
            self.confirm("自動協議", "帕萊斯權限卡")
            # Ticket OCR is informational only. Each submission still needs
            # a real reward dismissal and five complete return-page frames.
            self.rewards(require_reward=True,
                         return_when=lambda v: self.resolve_cube_state(v) is not None)
            self.task.log_info("帕萊斯立方：已確認領獎並返回，重新檢查自動協議按鈕")

    def wait_cube_ready(self):
        previous, stable = None, 0
        for _ in range(30):
            v = self.see()
            state = self.resolve_cube_state(v)
            # Unlike a binary enabled check, an unrecognized color must not
            # be counted as disabled. Only observed white/gray can settle.
            value = state[0] if state is not None else None
            stable = stable + 1 if value is not None and value == previous else int(value is not None)
            previous = value
            if value is not None and stable >= (3 if value else 5):
                return v, state
            self.task.sleep(.4)
        raise NeedsReview("帕萊斯立方頁面或自動協議按鈕顏色未穩定，未提交")

    @staticmethod
    def cube_state(v):
        if len(v.find("帕萊斯立方", area=(.07, .015, .38, .13), contains=False)) != 1:
            return None
        return DailyFlows.cube_button_state(v)

    def resolve_cube_state(self, v):
        state = self.cube_state(v)
        if state is not None or v.has("帕萊斯立方", area=(.07, .015, .38, .13), contains=False):
            return state
        # The adjacent help icon can merge into the header as a question mark.
        # Only re-read its observed text area after both controls and colors
        # establish the cube layout; do not accept the merged label as an alias.
        if self.cube_button_state(v) is None:
            return None
        title = self.reread_claim_button(v, (.125, .035, .209, .09), ("帕萊斯立方",))
        if title is not None:
            v.items.append(title)
        return self.cube_state(v)

    @staticmethod
    def cube_button_state(v):
        if (Engine.is_menu(v)
                or v.has("確認", "取消", "REWARD", area=CENTER, contains=False)):
            return None
        button = v.one("自動協議", area=(.76, .78, .96, .87), required=False)
        entrance = v.one("進入立方", area=(.76, .88, .97, .99), required=False)
        if button is None or entrance is None or not v.enabled(entrance):
            return None
        import cv2
        colors = []
        # Blank margins of the observed button exclude text, cost and icon.
        for area in ((.78, .81, .80, .84), (.87, .81, .88, .84)):
            patch = v.crop(area)
            if not patch.size:
                return None
            hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
            neutral = hsv[:, :, 1] < 35
            white = neutral & (hsv[:, :, 2] > 215)
            gray = neutral & (hsv[:, :, 2] >= 50) & (hsv[:, :, 2] <= 100)
            colors.append(True if white.mean() > .85 else False if gray.mean() > .85 else None)
        if colors[0] is None or colors[0] != colors[1]:
            return None
        return colors[0], button

    @staticmethod
    def cube_settled(v):
        return DailyFlows.cube_state(v) is not None

    @staticmethod
    def timed_entrance(v, stage):
        area = (.22, .22, .98, .85)
        matches = v.find(stage, area=area, contains=True)
        if len(matches) == 1:
            return matches[0]
        return None

    @staticmethod
    def timed_fixed_entrance(v, stage):
        """The observed magician card scrolls its title, not its position."""
        if stage != "雷塔爾吉亞的魔術師" or Engine.is_menu(v):
            return None
        if not (v.has("限時據點", area=(.07, .015, .38, .13), contains=False)
                and v.has("阿爾克那", area=(.45, .10, .68, .19), contains=False)):
            return None
        # Other fixed labels anchor the complete 4+2 overview. A detail page,
        # moved grid or different category must never become a blind click.
        anchors = [("虛空涅槃者", (.22, .36, .34, .43)),
                   ("虛空抹殺者", (.39, .36, .51, .43)),
                   ("虛空屠殺者", (.57, .36, .69, .43)),
                   ("虛空蔑視者", (.74, .36, .87, .43)),
                   ("虛空流亡者", (.22, .67, .34, .74))]
        if not all(len(v.find(name, area=area, contains=False)) == 1 for name, area in anchors):
            return None
        if not v.has("任務", area=(.40, .73, .49, .81), contains=False):
            return None
        return Text("魔術師入口卡片", .47, .59, .01, .02)

    def open_timed_entrance(self, stage):
        fixed_frames = 0
        for _ in range(20):
            v = self.see()
            fixed = self.timed_fixed_entrance(v, stage)
            fixed_frames = fixed_frames + 1 if fixed is not None else 0
            token = fixed if fixed_frames >= 3 else None
            if stage != "雷塔爾吉亞的魔術師":
                token = self.timed_entrance(v, stage)
            if token is not None:
                self.click(token)
                # The entrance is navigation only; verify the destination
                # before permitting any sweep or ticket expenditure.
                self.expect(stage, area=(.73, .14, .98, .35))
                return
            self.task.sleep(.5)
        raise NeedsReview(f"未能確認限時據點入口版面：{stage}")

    def timed(self):
        target = self.task.config["限時據點關卡"]
        if target == "略過":
            return "設定為略過"
        category, stage = TIMED[target]
        if category == "晨星綻放石":
            stage = "現成歡樂68號"
        self.plaza("限時據點")
        if self.see().has(stage, area=(.73, .14, .98, .35)):
            return self.sweep(stage, resource="timed")
        self.tap(category, area=(.2, .08, .96, .3))
        v = self.see()
        if not v.count(3, area=TOP, allow_overflow=True)[1][0]:
            return "今日票券已用完"
        if category == "晨星綻放石":
            self.tap("進入", area=(.25, .22, .98, .97), contains=True)
            self.expect(stage)
        else:
            self.open_timed_entrance(stage)
        return self.sweep(stage, resource="timed")

    def corridors(self):
        results = []
        for name in ("太陽迴廊", "月亮迴廊", "星辰迴廊"):
            self.plaza("星際迴廊")
            v = self.corridor_overview()
            row = v.one(name, area=RIGHT)
            area = (.88, row.cy, .98, row.cy+.08)
            if v.has("CLOSED", area=area):
                results.append(f"{name}未開放")
                continue
            self.navigate_checked(f"選擇{name}",
                                  lambda frame: self.corridor_row_target(frame, name),
                                  lambda frame: self.corridor_enter_target(frame, name) is not None)
            self.navigate_checked(f"進入{name}",
                                  lambda frame: self.corridor_enter_target(frame, name),
                                  lambda frame: self.corridor_detail_ready(frame, name))
            button, floor = self.wait_corridor_detail(name)
            attempts = 0
            while button is not None and attempts < 3:
                self.click(button)
                attempts += 1
                won = self.skip_battle()
                if not won:
                    results.append(f"{name}本次失敗，停止該迴廊")
                    break
                button, floor = self.wait_corridor_detail(name, previous_floor=floor)
            else:
                if button is not None:
                    raise NeedsReview(f"{name}已完成 3 場，進入仍可用；未再次出戰")
                results.append(f"{name}完成" if attempts else f"{name}次數已用完")
        return "；".join(results)

    def corridor_row_target(self, v, name):
        if self.is_menu(v) or not all(v.one(label, area=RIGHT, required=False) for label in
                                    ("太陽迴廊", "月亮迴廊", "星辰迴廊")):
            return None
        row = v.one(name, area=RIGHT, required=False)
        area = (.88, row.cy, .98, row.cy+.08)
        if v.has("CLOSED", area=area):
            return None
        return row

    def corridor_enter_target(self, v, name):
        row = self.corridor_row_target(v, name)
        if row is None or not v.enabled(row):
            return None
        button = v.one("進入", area=BOTTOM, required=False)
        return button if button and v.enabled(button) else None

    def corridor_detail_ready(self, v, name):
        # The overview also contains the corridor name and an Enter button.
        # Identify the detail page before checking its battle button.
        if self.is_menu(v) or any(v.has(other, area=RIGHT, contains=False)
                                  for other in ("太陽迴廊", "月亮迴廊", "星辰迴廊") if other != name):
            return False
        return (v.one(name, area=(.80, .24, .96, .40), required=False) is not None
                and v.has("編制條件", "建議戰鬥力", area=(.77, .32, .98, .52))
                and v.one("進入", area=CORRIDOR_CHALLENGE_AREA, required=False) is not None
                and not v.has("通知", "確認", "取消", "REWARD", "VICTORY", "DEFEAT",
                              area=CENTER, contains=False))

    def wait_corridor_detail(self, name, *, previous_floor=None):
        previous, stable = None, 0
        for _ in range(30):
            v = self.see()
            key = button = floor = None
            if self.corridor_detail_ready(v, name):
                button = v.one("進入", area=CORRIDOR_CHALLENGE_AREA)
                available = v.corridor_entry_available(button)
                if available is False:
                    button = None
                    key = ("disabled",)
                elif available is True:
                    floor = v.corridor_floor_marker()
                    # After victory, the next floor must be visible before
                    # we submit again. Three stable frames also reject fades.
                    if floor is not None and (previous_floor is None
                                              or v.corridor_floor_changed(previous_floor, floor)):
                        key = ("ready", floor.tobytes())
            stable = stable + 1 if key is not None and key == previous else int(key is not None)
            previous = key
            if stable >= 3:
                return button, floor
            self.task.sleep(.4)
        raise NeedsReview(f"{name}內頁進入按鈕或下一層尚未確認，未重新提交戰鬥")

    def corridor_overview(self):
        # The page title appears before the entrance animation finishes.
        # Wait for the actual cards, not just the title at the top left.
        previous = None
        for _ in range(30):
            v = self.see()
            if all(v.one(name, area=RIGHT, required=False) is not None for name in
                   ("太陽迴廊", "月亮迴廊", "星辰迴廊")):
                positions = tuple((round(v.one(name, area=RIGHT).cx, 2),
                                   round(v.one(name, area=RIGHT).cy, 2))
                                  for name in ("太陽迴廊", "月亮迴廊", "星辰迴廊"))
                if positions == previous:
                    return v
                previous = positions
            elif v.has("編制條件", "編制條件：", "編制條件:", "建議戰鬥力", area=(.77, .32, .98, .52)):
                self.click(Text("返回迴廊列表", .038, .055, .01, .01))
                previous = None
            self.task.sleep(.5)
        raise NeedsReview("星際迴廊載入後仍未辨識到完整的太陽／月亮／星辰入口")

    def strategy_keys(self, v):
        if self.strategy_state(v) != "對戰列表":
            raise NeedsReview("尚未進入策略戰對戰列表，未讀取鑰匙或刷新")
        count = v.count(6, area=TOP, required=False)
        if count is not None:
            return count[1][0]
        # At 900p the icon and plus button can merge into OCR such as 0%6+.
        # Re-read the isolated digits, never replace '%' with '/' or guess zero.
        if not (v.has("策略戰", area=TOP, contains=False)
                and v.has("對戰列表", area=TOP, contains=False)):
            raise NeedsReview("策略戰鑰匙重讀缺少頁面標題")
        import cv2
        patch = v.crop((.63, .035, .661, .085))
        if patch.size:
            for scale, contrast in ((2, False), (3, True)):
                image = cv2.resize(patch, None, fx=scale, fy=scale)
                if contrast:
                    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
                    image = cv2.cvtColor(cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX),
                                         cv2.COLOR_GRAY2BGR)
                readings = self.task.ocr(frame=image, threshold=.9)
                if len(readings) == 1 and re.fullmatch(r"\d+\s*/\s*6", readings[0].name.strip()):
                    value = fraction(readings[0].name, 6)
                    if value is not None:
                        return value[0]
        raise NeedsReview("策略戰鑰匙放大重讀仍不明確")

    @staticmethod
    def strategy_state(v):
        if v.has("聖鎧", area=TOP, contains=False):
            return None
        # Automatic list-clear reward shares its title with the paid refresh.
        # Require both result sentences and the single-button layout.
        if (v.has("刷新對戰列表", area=(.24, .25, .76, .36), contains=False)
                and v.has("已戰勝對戰列表中的所有對手，列表已重新整理。",
                          area=(.30, .49, .72, .57), contains=False)
                and v.has("獲得了額外的勝利獎勵。", area=(.30, .54, .72, .61), contains=False)
                and v.one("確認", area=(.40, .64, .60, .74), required=False) is not None
                and not v.has("取消", "連勝", "星光石", area=CENTER)):
            return "全勝獎勵"
        if v.has("週聯賽獎勵", area=(.2, .05, .8, .4), contains=False):
            return "週聯賽獎勵"
        if v.has("防禦紀錄資訊", area=CENTER, contains=False):
            return "防禦紀錄資訊"
        if (v.has("策略戰", area=TOP, contains=False)
                and v.has("對戰列表", area=TOP, contains=False)
                and not v.has("刷新對戰列表", area=CENTER, contains=False)):
            return "對戰列表"
        return None

    @staticmethod
    def strategy_entry(v):
        if not v.has("聖鎧", area=TOP, contains=False):
            return None
        entries = v.find("策略戰", area=(.40, .74, .60, .85), contains=False)
        return entries[0] if len(entries) == 1 else None

    @staticmethod
    def strategy_defense_body(v):
        return (v.has("依防御战斗结果，分数发生变动。", "依防禦戰鬥結果，分數發生變動。",
                      area=(.38, .34, .63, .40), contains=False)
                and v.has("戰鬥結果現況", area=(.44, .41, .57, .47), contains=False)
                and v.has("勝利次數", area=(.40, .47, .49, .53), contains=False)
                and v.has("戰敗次數", area=(.52, .47, .61, .53), contains=False)
                and len(v.find("確認", area=(.40, .65, .60, .74), contains=False)) == 1
                and not v.has("取消", "購買", "刷新對戰列表", area=CENTER))

    def resolve_strategy_state(self, v):
        if self.strategy_season_notice(v) is not None:
            return "賽季開始通知"
        state = self.strategy_state(v)
        if state is not None:
            return state
        # The heading's decorative icon may merge into OCR as a character.
        # Establish the defense-result dialog by its body, then read only the
        # heading text. Never accept the corrupted full-screen label as an alias.
        if self.strategy_defense_body(v):
            token = self.reread_claim_button(v, (.285, .275, .382, .32), ("防禦紀錄資訊",))
            if token is not None:
                v.items.append(token)
                return self.strategy_state(v)
        return None

    def resolve_strategy_entry(self, v):
        entry = self.strategy_entry(v)
        if entry is not None or not v.has("聖鎧", area=TOP, contains=False):
            return entry
        if v.find("策略戰", area=(.40, .74, .60, .85), contains=False):
            # Multiple exact candidates are ambiguous, not missing text.
            return None
        token = self.reread_claim_button(v, (.482, .773, .535, .830), ("策略戰",), threshold=.8)
        if token is not None:
            v.items.append(token)
        return self.strategy_entry(v)

    def open_strategy(self):
        # Retrying is allowed only while the same complete entrance page is
        # still visible. Never retry navigation over a dialog or loading frame.
        card_frames = state_frames = attempts = 0
        previous_state = None
        for _ in range(60):
            v = self.see()
            state = self.resolve_strategy_state(v)
            if state is not None or self.strategy_promotion(v):
                state = state or self.strategy_promotion_kind(v)
                state_frames = state_frames + 1 if state == previous_state else 1
                previous_state = state
                card_frames = 0
                if state_frames >= 3:
                    return True
            else:
                previous_state = None
                state_frames = 0
                entry = self.resolve_strategy_entry(v)
                card_frames = card_frames + 1 if entry is not None else 0
                if entry is not None and v.has("正在結算中", area=v.around(entry, .12, .12)):
                    if card_frames >= 3:
                        return False
                elif card_frames >= (3 if attempts == 0 else 8):
                    if attempts >= 3:
                        break
                    self.click(Text("策略戰卡片", entry.cx-.005, entry.cy-.25, .01, .01))
                    attempts += 1
                    card_frames = 0
            self.task.sleep(.4)
        if attempts == 0:
            raise NeedsReview("策略戰入口標籤放大重讀仍不完整，未點擊卡片；未刷新")
        raise NeedsReview("尚未進入策略戰對戰列表，入口未回應或仍在載入；未刷新")

    def strategy_screen(self, *labels, area=FULL, seconds=15, key_rewards=None,
                        read_keys=False, key_before=None, completed_target=None):
        previous, stable, promotions = None, 0, 0
        clear_stable, clear_submitted = 0, False
        defense_stable, defense_submitted = 0, False
        season_handled = False
        last_state = "未知／載入畫面"
        last_keys = None
        for _ in range(max(3, int(seconds/.4))):
            v = self.see()
            if self.strategy_promotion(v):
                promotions += 1
                if promotions > 3:
                    break
                self.rewards(wait_initial=True)
                previous, stable = None, 0
                clear_stable = defense_stable = 0
                continue
            state = self.resolve_strategy_state(v)
            last_state = state or "未知／載入畫面"
            if state == "賽季開始通知":
                if season_handled:
                    raise NeedsReview("賽季開始通知再次出現，尚未回到策略戰列表")
                self.rewards(wait_initial=True)
                season_handled = True
                previous, stable = None, 0
                clear_stable = defense_stable = 0
                continue
            # Defense results can interrupt entry, battle settlement or a
            # refreshed list. Dismiss once, then still require the target page.
            if state == "防禦紀錄資訊":
                confirm = v.one("確認", area=(.40, .65, .60, .74), required=False)
                ready = self.strategy_defense_body(v) and confirm is not None and v.enabled(confirm)
                defense_stable = defense_stable + 1 if ready else 0
                if defense_stable >= 3 and not defense_submitted:
                    self.click(confirm)
                    defense_submitted = True
                previous, stable, clear_stable = None, 0, 0
                self.task.sleep(.4)
                continue
            defense_stable = 0
            if state == "全勝獎勵":
                confirm = v.one("確認", area=(.40, .64, .60, .74))
                clear_stable = clear_stable + 1 if v.enabled(confirm) else 0
                if clear_stable >= 3 and not clear_submitted:
                    self.click(confirm)
                    clear_submitted = True
                previous, stable = None, 0
                self.task.sleep(.4)
                continue
            clear_stable = 0
            valid = state is not None and state in labels and (not clear_submitted or state == "對戰列表")
            signature, required = state, 3
            mismatch = False
            if read_keys and state == "對戰列表":
                try:
                    last_keys = self.strategy_keys(v)
                except NeedsReview:
                    last_keys = None
                valid = valid and last_keys is not None
                signature = (state, last_keys)
                if valid and key_before is not None:
                    expected = key_before - 1 + int(clear_submitted)
                    mismatch = last_keys != expected
                    if mismatch:
                        # skip_battle has already required VICTORY / DEFEAT.
                        # Also require this opponent to stop being a fresh
                        # challenge, or a confirmed automatic list refresh.
                        settled = clear_submitted or (
                            completed_target is not None
                            and v.has("勝利", "重新挑戰", contains=False,
                                      area=v.around(completed_target, .075, .045))
                            and not v.has("挑戰", contains=False,
                                          area=v.around(completed_target, .075, .045)))
                        valid = valid and settled
                        signature = (state, last_keys, settled)
                        # Give a stale counter more time to catch up before
                        # accepting a stable live balance after settlement.
                        required = 6
            stable = stable + 1 if valid and signature == previous else (1 if valid else 0)
            previous = signature if valid else None
            if stable >= required:
                if read_keys and state == "對戰列表":
                    v.strategy_key_count = last_keys
                    if key_before is None:
                        detail = f"戰前確認 {last_keys}/6"
                    else:
                        detail = (f"戰前 {key_before}/6；戰後 {last_keys}/6；"
                                  f"全勝獎勵 +{int(clear_submitted)}；預期 {expected}/6")
                        if mismatch:
                            detail += "；結算及對手狀態已確認，依穩定剩餘鑰匙繼續"
                    self.task.info_set("策略戰鑰匙", detail)
                if clear_submitted and key_rewards is not None:
                    # Observed list-clear reward: one Saint Armor key. Credit
                    # only after the confirmation has returned to the list.
                    key_rewards.append(1)
                return v
            self.task.sleep(.4)
        if read_keys and last_state == "對戰列表":
            detail = f"目前讀值 {last_keys if last_keys is not None else '不明'}/6"
            if key_before is not None:
                detail = (f"戰前 {key_before}/6；{detail}；全勝獎勵 +{int(clear_submitted)}；"
                          f"預期 {key_before-1+int(clear_submitted)}/6")
            raise NeedsReview(f"策略戰鑰匙扣除／數值或對手結算狀態尚未穩定（{detail}）；未再次挑戰")
        if clear_submitted:
            raise NeedsReview("策略戰全勝獎勵已確認，但尚未回到對戰列表；未重複點擊")
        if defense_submitted:
            raise NeedsReview("策略戰防禦紀錄已確認，但尚未回到預期頁面；未重複點擊")
        raise NeedsReview(f"策略戰等待{'／'.join(labels)}逾時；目前為{last_state}，未繼續操作")

    def retry_strategy_challenge(self, source, target):
        """Retry opening one opponent's preparation screen before spending a key."""
        opponent_area = (.39, target.cy-.045, .52, target.cy-.006)
        button_area = source.around(target, .035, .025)

        def opponent(page):
            return sorted(t.key for t in page.within(opponent_area) if not t.key.isdecimal())

        identity = opponent(source)
        message = "策略戰進場未確認，無法確認同一對手及鑰匙，未重試"
        for observation in range(3):
            if observation:
                self.task.sleep(.4)
            v = self.see()
            state = self.strategy_state(v)
            if (state is None
                    and v.has("策略戰", area=TOP, contains=False)
                    and v.one("跳過戰鬥", area=BOTTOM, required=False) is not None):
                return  # Preparation finished just after the initial wait.
            if (not identity or state != "對戰列表"
                    or v.has("確認", "取消", "通知", "跳過戰鬥", "REWARD", area=CENTER, contains=False)
                    or opponent(v) != identity):
                raise NeedsReview(message)
            button = v.one("挑戰", area=button_area, required=False)
            if button is None or not v.enabled(button) or self.strategy_keys(v) != source.strategy_key_count:
                raise NeedsReview(message)
        self.click(button)

    def strategy(self):
        v = self.see()
        if not (self.resolve_strategy_state(v) or self.strategy_promotion(v)):
            if self.resolve_strategy_entry(v) is None:
                self.menu("聖鎧")
            if not self.open_strategy():
                return "策略戰正在結算，暫無法挑戰；鑰匙未使用"
        refreshes = 0
        for _ in range(35):
            v = self.strategy_screen("週聯賽獎勵", "對戰列表", read_keys=True)
            if v.has("週聯賽獎勵"):
                if not v.has("重新配置週聯賽段位"):
                    raise NeedsReview("策略戰結算獎勵內容尚未辨識完整")
                self.tap("確認", area=BOTTOM)
                self.rewards()
                continue
            before = v.strategy_key_count
            if before == 0:
                return "鑰匙已用完"
            targets = [t for t in v.within((.5, .22, .97, .98)) if exact_challenge(t.text)]
            targets = sorted([t for t in targets if v.enabled(t)], key=lambda t: t.cy)
            if targets:
                target = targets[0]
                self.click(target)
                self.skip_battle(strategy=True, retry_entry=lambda: self.retry_strategy_challenge(v, target))
                after = self.strategy_screen("對戰列表", read_keys=True,
                                             key_before=before, completed_target=target)
                if after.strategy_key_count == 0:
                    return "鑰匙已用完"
                continue
            # Check the lower part before deciding every opponent was tried.
            self.task.scroll_relative(.83, .72, -3)
            self.task.sleep(.5)
            v = self.strategy_screen("對戰列表", read_keys=True)
            if v.strategy_key_count == 0:
                return "鑰匙已用完"
            if any(exact_challenge(t.text) and v.enabled(t) for t in v.within(RIGHT)):
                continue
            if refreshes >= 10:
                return "已達本輪刷新上限，仍有鑰匙待處理"
            # This is navigation to a reviewed confirmation, not a purchase.
            self.click(Text("刷新列表", .887, .138, .012, .025))
            if not self.confirm_strategy_refresh():
                return "刷新資源／次數不足，仍有鑰匙待處理"
            refreshes += 1
        raise NeedsReview("策略戰超過處理上限")

    def confirm_strategy_refresh(self):
        # The modal blurs the background balance. User-authorized refreshes
        # must not depend on matching that obscured gold icon or its digits.
        stable = 0
        for _ in range(20):
            v = self.see()
            ready = (v.has("刷新對戰列表", area=CENTER, contains=False)
                     and v.has("連勝", area=CENTER)
                     and v.one("取消", area=CENTER, required=False) is not None)
            if not ready:
                stable = 0
                self.task.sleep(.4)
                continue
            if v.has("不足", "0/10", area=CENTER):
                self.tap("取消", area=CENTER)
                return False
            if any(re.fullmatch(re.escape(norm("今日剩餘次數")) + r"[|丨:：]?0", t.key) for t in v.within(CENTER)):
                self.tap("取消", area=CENTER)
                return False
            if v.has("星光石", area=CENTER):
                raise NeedsReview("刷新框出現星光石，未提交")
            confirm = v.one("確認", area=CENTER, required=False)
            stable = stable + 1 if confirm is not None and v.enabled(confirm) else 0
            if stable >= 3:
                self.click(confirm)
                try:
                    self.strategy_screen("對戰列表", seconds=18)
                except NeedsReview as exc:
                    raise NeedsReview(f"刷新已提交，返回對戰列表未完成；未重複提交：{exc}") from exc
                return True
            self.task.sleep(.4)
        raise NeedsReview("刷新對戰列表確認框尚未穩定，未提交")

    def event(self):
        # Activity support is shipped with the program, not selected by an old
        # homepage config or a saved Windows schedule snapshot.
        return self.current_activity_assaults()

    def event_missions(self):
        return self.run_activities((CURRENT_EVENT_KIND,), self.activity_missions)

    def missions(self):
        self.menu("任務")
        for label in ("每日任務", "每週任務"):
            self.tap(label, area=LEFT)
            self.claim_all(require_button=True)
        return "每日及每週的任務／點數獎勵已檢查"

    def dispatch_claim_button(self, v):
        claim = self.claim_button(v)
        if claim is not None and .83 < claim.cx < .96 and claim.cy > .87:
            return claim
        return self.reread_claim_button(v, (.84, .89, .95, .95))

    def dispatch_ready(self):
        previous = None
        stable = 0
        for _ in range(30):
            v = self.see()
            counter = v.count(area=(.4, .86, .57, 1), required=False)
            page_ready = (not self.is_menu(v)
                     and v.has("地區派遣", area=(.07, .015, .38, .13), contains=False)
                     and v.has("地區派遣資訊", area=(.4, .10, .6, .23), contains=False)
                     and (v.has("派遣完成", "派遣中", "領取獎勵", "派遣",
                                area=(.4, .20, .98, .86), contains=False)
                          or any(re.fullmatch(r"派遣中[口〇○◯O0]?", t.key)
                                 for t in v.within((.83, .2, .96, .86))))
                     and counter is not None)
            claim = self.dispatch_claim_button(v) if page_ready else None
            if page_ready and claim is not None:
                state = (counter[1], v.enabled(claim), round(claim.cx, 2), round(claim.cy, 2))
                stable = stable + 1 if state == previous else 1
                previous = state
                if stable >= 3:
                    return v, claim
            else:
                stable = 0
                previous = None
            self.task.sleep(.4)
        missing = "右下角一鍵領取文字仍無法確認" if page_ready and claim is None else "完整頁面、派遣次數或列表狀態尚未穩定"
        raise NeedsReview(f"地區派遣：{missing}；未點擊或判定已領完")

    def dispatch(self):
        self.menu("地區派遣")
        v, claim = self.dispatch_ready()
        if not v.enabled(claim):
            return "目前沒有已完成派遣可領"
        self.click(claim)
        self.expect("派遣完成", "重新派遣")
        self.tap("重新派遣", area=BOTTOM)
        v = self.expect("派遣中")
        if v.one("重新派遣", required=False):
            raise NeedsReview("重新派遣後仍停留獎勵頁")
        return "已領取並沿用原隊伍重新派遣"

    def guild_entry_ready(self, v):
        return not self.is_menu(v) and (
            v.has("REWARD", area=CENTER, contains=False)
            or (v.has("公會", area=(.07, .015, .38, .13), contains=False)
                and v.has("公會商店", area=(.5, .88, .98, 1))))

    def guild(self):
        self.menu("公會", arrived=self.guild_entry_ready)
        self.expect("REWARD", "公會商店", seconds=15)
        self.rewards()
        # OCR can join all three bottom navigation buttons into one token.
        self.expect("公會商店", area=(.5, .88, .98, 1))
        self.click(Text("公會商店", .798, .939, .01, .01))
        v = self.expect("星光石", "金幣支援箱")
        star = v.one("星光石", area=(.15, .25, .6, .65), contains=True, required=False)
        # Purchased items move to the end. Gold becomes the first card once
        # today's starlight is sold out; don't require its off-screen name.
        if star is None and not v.has("金幣支援箱", area=(.15, .25, .26, .65)):
            raise NeedsReview("公會商品列表未確認，未購買")
        if star and not v.has("SOLDOUT", "0/1", area=v.around(star, .11, .18)):
            self.click(star)
            v = self.guild_star_purchase_ready()
            if v is None:
                self.close_purchase_quantity_dialog()
            else:
                price = v.field("總購買價格")
                if price.key != "10":
                    raise NeedsReview("公會星光石價格不符已示範的 10 活動證明")
                self.tap("購買", area=(.3, .60, .8, .95), enabled=True)
                self.expect("REWARD", "點擊以繼續")
                self.rewards()
        self.close(GUILD_SHOP_CLOSE_AREA)
        self.tap("公會捐獻")
        for name in ("黃金", "公會活動證明"):
            for _ in range(3):
                v = self.expect("公會捐獻")
                label = v.one(name, area=(.2, .25, .62, .65), contains=True)
                column = (label.cx-.075, .5, label.cx+.075, .85)
                remaining = v.count(3, area=column)[1][0]
                if remaining == 0:
                    break
                button = self.donation_button(v, column, name)
                if not v.enabled(button):
                    break
                self.click(button)
                self.rewards()
                updated = False
                for _ in range(15):
                    v = self.see()
                    try:
                        updated = v.count(3, area=column)[1][0] == remaining-1
                    except NeedsReview:
                        pass
                    if updated:
                        break
                    self.task.sleep(.3)
                if not updated:
                    raise NeedsReview("捐獻後剩餘次數未減少")
        self.close((.74, .15, .88, .32))
        self.tap("公會任務", area=BOTTOM, contains=True)
        self.claim_all(require_button=True)
        return "公會商店、黃金／活動證明捐獻及任務已檢查"

    def guild_star_purchase_ready(self):
        previous, stable = None, 0
        for _ in range(25):
            v = self.see()
            state = None
            if (v.has("購買商品", area=PURCHASE_TITLE_AREA, contains=False)
                    and v.has("星光石", area=(.31, .29, .65, .38), contains=False)
                    and not v.has("REWARD", "通知", area=CENTER, contains=False)):
                count = v.count(1, area=(.23, .55, .35, .64), required=False)
                button = v.one("購買", area=(.40, .70, .60, .78), required=False)
                if button is not None:
                    value = count[1] if count is not None else None
                    if value is None:
                        # Whole-frame OCR can drop the narrow denominator
                        # (每日購買1/次). Re-read the badge by itself.
                        badge = self.reread_claim_button(
                            v, (.214, .574, .30, .613), ("每日購買0/1次", "每日購買1/1次"))
                        value = fraction(badge.key, 1) if badge is not None else None
                    enabled = v.enabled(button)
                    if value == (0, 1) and not enabled:
                        state = "sold_out"
                    elif value == (1, 1) and enabled:
                        state = "available"
            stable = stable + 1 if state is not None and state == previous else (1 if state else 0)
            previous = state
            if state == "sold_out" and stable >= 5:
                return None
            if state == "available" and stable >= 3:
                return v
            self.task.sleep(.4)
        raise NeedsReview("公會星光石購買次數與按鈕未穩定，未提交")

    @staticmethod
    def donation_button(v, column, name):
        area = (column[0], .70, column[2], .85)
        button = v.one("捐獻", area=area)
        price = v.field("捐獻", area=area)
        # The gold coin icon can be recognized as © or a bullet. The heading and
        # its own footer are already checked; never select the starlight card.
        if not re.fullmatch(r"[^\w,]*\d[\d,]*", price.key):
            raise NeedsReview(f"{name} 捐獻費用按鈕辨識不明確")
        return button

    def passes(self):
        self.menu("通行證")
        v = self.event_wait(lambda page: self.support_pass_tabs(page) or self.special_pass_page(page)
                            or page.has("支援通行證", area=PASS_CATEGORIES, contains=False)
                            or self.breakthrough_page(page),
                            "通行證分頁尚未載入")
        checked = []
        if v.has("特別通行證", area=PASS_CATEGORIES, contains=False):
            if not self.special_pass_page(v):
                self.tap("特別通行證", area=PASS_CATEGORIES)
                self.event_wait(self.special_pass_page, "特別通行證尚未載入")
            self.claim_all(labels=("任務一鍵領取",))
            self.claim_pass(SPECIAL_PASS)
            checked.append("特別通行證")
            v = self.see()
        direct_breakthrough = self.breakthrough_page(v)
        if not direct_breakthrough and not self.support_pass_tabs(v):
            if v.has("支援通行證", area=PASS_CATEGORIES, contains=False):
                self.tap("支援通行證", area=PASS_CATEGORIES)
            else:
                # With support retired, breakthrough occupies the very same
                # slot. Require its positive label, not a missing support OCR.
                button = self.pass_below_special(v)
                if button is None:
                    raise NeedsReview("特別通行證下方分類未確認")
                if button.key == norm("突破通行證"):
                    def stable_breakthrough(page):
                        page.breakthrough_target = self.pass_below_special(page)
                        return (page.breakthrough_target is not None
                                and page.breakthrough_target.key == norm("突破通行證"))
                    v = self.event_wait(stable_breakthrough, "突破通行證位置尚未穩定")
                    button = v.breakthrough_target
                    direct_breakthrough = True
                    checked.append("支援通行證未開放")
                self.click(button)
            if not direct_breakthrough:
                self.event_wait(self.support_pass_tabs, "支援通行證子分頁尚未載入")
        if not direct_breakthrough:
            self.claim_all(labels=("任務一鍵領取",))
            for name in SUPPORT_PASSES:
                self.claim_pass(name)
            checked.append("三種支援通行證")
            self.open_breakthrough_pass()
        v = self.event_wait(self.breakthrough_pass_names, "未辨識到突破通行證子分頁",
                            stability_key=lambda page: tuple(map(norm, self.breakthrough_pass_names(page))))
        for name in self.breakthrough_pass_names(v):
            self.claim_pass(name)
        checked.append("可見突破通行證")
        return "、".join(checked) + "已檢查"

    def pass_below_special(self, v):
        if (not self.special_pass_page(v)
                or v.has("支援通行證", area=PASS_CATEGORIES, contains=False)
                or v.has("REWARD", "確認", "取消", area=CENTER, contains=False)):
            return None
        area = (.055, .263, .165, .322)
        labels = ("支援通行證", "突破通行證")
        hits = v.find(*labels, area=area, contains=False)
        if len(hits) > 1:
            raise NeedsReview("通行證分類不唯一")
        return hits[0] if hits else self.reread_claim_button(v, area, labels)

    def breakthrough_page(self, v):
        return any(v.has(name, area=(.27, .14, .79, .35), contains=False)
                   for name in self.breakthrough_pass_names(v))

    @staticmethod
    def breakthrough_pass_names(v):
        return [t.text for t in sorted(v.within((.035, .18, .17, .75)), key=lambda t: t.cy)
                if ("通行证" in t.key and "VOL" in t.key)
                or re.fullmatch(r"作战突破路条VOL\.?[0-9]+", t.key)]

    def open_breakthrough_pass(self):
        v = self.see()
        if not self.support_pass_tabs(v):
            raise NeedsReview("支援通行證分頁尚未完整，未切換突破通行證")
        area = ((.055, .466, .165, .53) if v.has("特別通行證", area=PASS_CATEGORIES, contains=False)
                else (.055, .397, .165, .445))
        hits = v.find("突破通行證", area=area, contains=False)
        if len(hits) > 1:
            raise NeedsReview("突破通行證入口不唯一")
        target = hits[0] if hits else self.reread_claim_button(v, area, ("突破通行證",))
        if target is None:
            raise NeedsReview("突破通行證入口局部重讀仍無法確認")
        self.click(target)

    def claim_pass(self, name):
        self.tap(name, area=LEFT)
        self.expect(name, area=(.27, .14, .79, .35))
        self.task.sleep(.5)
        self.rewards()
        v = self.see()
        special = name == SPECIAL_PASS
        area = (.275, .36, .80, .53) if special else (.275, .36, .80, .81)
        color = "amber" if special else "yellow"
        if special and not self.special_pass_page(v):
            raise NeedsReview("特別通行證頁面尚未確認")
        targets = v.outline_targets(area, color=color)
        targets += v.outline_targets(area, color="blue")
        if targets:
            self.click(sorted(targets, key=lambda t: (t.cy, t.cx))[0])
            self.expect("REWARD", "點擊以繼續")
            self.rewards()
            v = self.see()
            if v.outline_targets(area, color=color):
                raise NeedsReview(f"{name} 領取後仍有亮框，需確認是否已領完")
        tab = v.one(name, area=LEFT)
        if self.red_mark(v, (.155, tab.cy-.04, .17, tab.cy+.015)):
            message = f"{name} 左側仍有紅點，獎勵尚未確認領完"
            if not special:
                raise NeedsReview(message)
            # This pass can retain its badge with premium rewards locked.
            # Verify the free track and task claim independently.
            self.event_wait(self.special_pass_free_rewards_done, message)

    def special_pass_free_rewards_done(self, v):
        if (not self.special_pass_page(v)
                or not v.has("購買路條", area=(.78, .89, .96, .97), contains=False)
                or v.has("REWARD", "每日任務", "每週任務", "限定任務", area=CENTER, contains=False)):
            return False
        button = self.resolve_claim_button(v, ("任務一鍵領取",))
        area = (.275, .36, .80, .53)
        return (button is not None and not v.enabled(button)
                and not v.outline_targets(area, color="amber") and not v.outline_targets(area, color="blue"))
