import json
import re
import sys
import time
import unicodedata
from dataclasses import asdict
from pathlib import Path

from .policy import NeedsReview, Result, is_free, roman_value
from .vision import View, Text, norm, FULL, TOP, BOTTOM, CENTER, RIGHT, LEFT

SUPPORT_PASSES = ("啟示錄支援通行證", "旅程支援通行證", "聖鎧支援通行證")
SPECIAL_PASS = "拉維斯塔高級通行證"
PASS_CATEGORIES = (.034, .09, .17, .53)
PURCHASE_TITLE_AREA = (.20, .19, .33, .29)
GUILD_SHOP_CLOSE_AREA = (.80, .15, .90, .28)


class Engine:
    def __init__(self, task):
        self.task = task
        self.clicks = 0
        self.started = time.monotonic()
        self.results = []
        self.current = "啟動"
        self.folder = Path("runs") / time.strftime("%Y%m%d-%H%M%S")
        self.folder.mkdir(parents=True, exist_ok=True)
        driver = getattr(getattr(task, "executor", None), "interaction", None)
        if driver is not None:
            import ok
            window = getattr(driver, "hwnd_window", None)
            (self.folder / "runtime.json").write_text(json.dumps({
                "python": sys.executable, "framework": ok.__file__,
                "driver": type(driver).__name__,
                "game_foreground": window.is_foreground() if window is not None else None,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        if driver is not None and callable(getattr(driver, "begin_trace", None)):
            driver.begin_trace(self.folder)

    def see(self):
        self.task.next_frame()
        frame = self.task.frame.copy()
        if frame.shape[1] < 1280 or not 1.70 < frame.shape[1]/frame.shape[0] < 1.90:
            raise NeedsReview("請使用橫向遊戲視窗，寬度至少 1280；目前擷取比例不符")
        boxes = self.task.ocr(frame=frame, threshold=.65)
        self.view = View(frame, boxes)
        self.view.repair_icon_counts(lambda patch: self.task.ocr(frame=patch, threshold=.9))
        if not self.is_menu(self.view) and not self.is_lobby(self.view):
            self.view.repair_lobby_labels(lambda patch: self.task.ocr(frame=patch, threshold=.8))
        return self.view

    def save(self, detail):
        self.task.screenshot(f"star_savior_{self.current}")
        payload = {"step": self.current, "detail": detail,
                   "ocr": [asdict(t) for t in self.view.items] if hasattr(self, "view") else []}
        (self.folder / "last-screen.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def record(self, status, detail):
        self.results.append(Result(self.current, status, detail))
        self.task.info_set(self.current, f"{status}：{detail}")
        (self.folder / "result.json").write_text(json.dumps(
            [asdict(r) for r in self.results], ensure_ascii=False, indent=2), encoding="utf-8")

    def click(self, token):
        if self.clicks >= 450 or time.monotonic()-self.started > 1800:
            raise NeedsReview("已達本輪點擊／時間上限，請檢查是否有重複流程")
        self.clicks += 1
        # Match okww's coordinate-click hold time. Its BaseWWTask.click
        # overrides the framework's 20 ms default with 200 ms.
        self.task.click_relative(token.cx, token.cy, down_time=.2, after_sleep=.8)
        # The next check owns the first post-click capture. Never attach
        # pre-click OCR to a later failure screenshot.
        self.__dict__.pop("view", None)

    def tap(self, *labels, area=FULL, contains=False, optional=False, enabled=False):
        end = time.monotonic() + 10
        while True:
            v = self.see()
            if optional or v.find(*labels, area=area, contains=contains) or time.monotonic() >= end:
                break
            self.task.sleep(.35)
        token = v.one(*labels, area=area, contains=contains, required=not optional)
        if token is None:
            return False
        if enabled and not v.enabled(token):
            return False
        self.click(token)
        return True

    def expect(self, *labels, area=FULL, seconds=8, required=True):
        end = time.monotonic()+seconds
        while True:
            v = self.see()
            if v.has(*labels, area=area):
                return v
            if time.monotonic() >= end:
                if not required:
                    return None
                raise NeedsReview(f"畫面未到達：{' / '.join(labels)}")
            self.task.sleep(.4)

    def navigate_checked(self, label, source, arrived):
        """Retry only reversible navigation on a positively identified source.

        Callers provide a live, available target and a distinct destination.
        Never use this for purchases, claims or battle/resource submissions.
        """
        previous, stable, ready, clicks = None, 0, 0, 0
        for _ in range(60):
            v = self.see()
            if arrived(v):
                ready += 1
                previous, stable = None, 0
                if ready >= 3:
                    return v
            else:
                ready = 0
                token = source(v)
                key = (token.key, round(token.cx, 2), round(token.cy, 2)) if token else None
                stable = stable + 1 if key is not None and key == previous else int(key is not None)
                previous = key
                # Give an already submitted transition longer to respond.
                if token is not None and stable >= (8 if clicks else 3):
                    if clicks >= 3:
                        raise NeedsReview(f"{label}：入口點擊 3 次後仍停在原頁，未繼續後續操作")
                    self.click(token)
                    clicks += 1
                    previous, stable = None, 0
            self.task.sleep(.4)
        raise NeedsReview(f"{label}：畫面切換未確認（入口點擊 {clicks} 次），未繼續後續操作")

    @staticmethod
    def strategy_promotion(v):
        return Engine.strategy_promotion_kind(v) is not None

    @staticmethod
    def strategy_promotion_kind(v):
        if not v.has("策略戰", area=(.43, .17, .57, .24), contains=False):
            return None
        promotion = v.has("晉級", area=(.4, .23, .6, .36), contains=False)
        demotion = v.has("降級", area=(.4, .23, .6, .36), contains=False)
        if promotion == demotion:
            return None
        if promotion and v.has("首次達成晉級獎勵", area=(.35, .38, .65, .47), contains=False):
            return "first_reward"
        ranks = [t for t in v.within((.4, .64, .6, .78))
                 if re.fullmatch(r"[\u4e00-\u9fff]{2,6}[1-9]?", t.key)]
        return ("rank" if promotion else "demotion") if len(ranks) == 1 else None

    @staticmethod
    def strategy_season_notice(v):
        if (v.one("賽季開始通知", area=(.42, .43, .69, .54), required=False) is None
                or len(v.find("賽季期間", area=(.43, .53, .76, .59), contains=True)) != 1
                or v.has("REWARD", "確認", "取消", area=CENTER, contains=False)):
            return None
        return v.one("點擊以繼續", area=(.43, .70, .59, .79), required=False)

    @staticmethod
    def pass_level_up(v):
        # A sparkle can split the heading inside a word (e.g. LE.VELUＰ).
        # Only tolerate punctuation above a centered pass name. The level
        # number itself is animated and is not needed to dismiss the overlay.
        if not any(re.sub(r"[.·•]", "", t.key) == "LEVELUP"
                   for t in v.within((.43, .29, .57, .345))):
            return False
        return v.one(*SUPPORT_PASSES, SPECIAL_PASS, area=(.42, .345, .58, .40),
                     required=False) is not None

    def rewards(self, maximum=18, wait_initial=False, require_reward=False, return_when=None):
        seen = 0
        quiet = 0
        pending = 0
        promotion_frames = 0
        promotion_previous = None
        promotion_clicked = set()
        season_frames = season_pending = 0
        season_clicked = False
        deadline = time.monotonic() + 30 if require_reward else None
        while seen < maximum:
            if deadline is not None and time.monotonic() >= deadline:
                raise NeedsReview("等待獎勵與返回頁面逾時，未繼續導航")
            v = self.see()
            season_notice = self.strategy_season_notice(v)
            if season_notice is not None:
                quiet = 0
                season_frames += 1
                if season_clicked:
                    season_pending += 1
                    if season_pending >= 20:
                        raise NeedsReview("賽季開始通知點擊後仍未消失；未重複點擊")
                elif season_frames >= 3:
                    self.click(season_notice)
                    season_clicked = True
                self.task.sleep(.35)
                continue
            season_frames = 0
            promotion_kind = self.strategy_promotion_kind(v)
            if promotion_kind is not None:
                quiet = 0
                promotion_frames = promotion_frames + 1 if promotion_kind == promotion_previous else 1
                promotion_previous = promotion_kind
                if promotion_kind in promotion_clicked:
                    pending += 1
                    if pending >= 20:
                        raise NeedsReview("策略戰段位變動畫面點擊後仍未關閉，未重複點擊")
                elif promotion_frames >= 3:
                    # This full-screen rank animation has no continue label.
                    # Click its lower blank area only after stable recognition.
                    label = "降級" if promotion_kind == "demotion" else "晉級"
                    self.click(Text(f"策略戰{label}下方空白", .495, .85, .01, .01))
                    promotion_clicked.add(promotion_kind)
                    pending = 0
                    seen += 1
                self.task.sleep(.35)
                continue
            promotion_frames = 0
            promotion_previous = None
            if (v.has("月卡商品", area=CENTER, contains=False)
                    and v.has("REWARD", area=CENTER, contains=False)
                    and v.has("30天星光石補給", "30天意志力補給", area=BOTTOM)):
                # This login reward has no continue prompt. The demonstrated
                # blank area below the supply rows dismisses it.
                self.click(Text("月卡獎勵下方空白", .495, .85, .01, .01))
                seen += 1
                quiet = pending = 0
                continue
            prompt = v.one("點擊以繼續", "點擊以確認", "點擊已確認", "點擊以跳過",
                           area=(.2, .70, .8, 1), required=False)
            pass_level = self.pass_level_up(v)
            if pass_level and prompt is not None:
                if (prompt.key != norm("點擊以繼續") or not (.41 <= prompt.cx <= .59 and .84 <= prompt.cy <= .95)
                        or v.has("確認", "取消", "購買", "購買等級", "購買路條", contains=False)):
                    raise NeedsReview("通行證升級提示不明確，未點擊")
            level_up = pass_level or any(re.fullmatch(r"LEVEL.?UP", t.key)
                                         for t in v.within((.4, .20, .6, .40)))
            if prompt is None:
                if level_up or v.has("REWARD", "VICTORY", "DEFEAT", "LEVELUP", "升級", area=CENTER, contains=False):
                    pending += 1
                    quiet = 0
                    if pending >= 20:
                        raise NeedsReview("獎勵動畫後仍未出現繼續提示")
                elif seen or wait_initial or require_reward or season_clicked:
                    # A blank/transitional frame is not proof of settlement.
                    # For sweeps, require an actual reward dismissal followed
                    # by five consecutive readings of the expected stage UI.
                    ready = ((not require_reward or seen > 0)
                             and (return_when is None or return_when(v)))
                    quiet = quiet + 1 if ready else 0
                    if quiet >= 5:
                        return seen
                else:
                    return seen
                self.task.sleep(.35)
                continue
            if not level_up and not v.has("REWARD", "VICTORY", "DEFEAT", "獲得獎勵", "LEVELUP", "升級", "獎勵"):
                raise NeedsReview("看見繼續提示，但未能確認獎勵或戰鬥結果頁")
            self.click(prompt)
            seen += 1
            quiet = pending = 0
        raise NeedsReview("獎勵畫面連續超過 18 張，停止檢查")

    @staticmethod
    def is_menu(v):
        return sum(v.has(s, area=(.50, .18, .95, .9)) for s in
                   ("付費商店", "燭光廣場", "地區派遣", "製作工坊")) >= 3

    @staticmethod
    def is_lobby(v):
        if Engine.is_menu(v):
            return False
        labels = v.lobby_labels()
        core = labels & {"管理", "總部", "觀測"}
        return len(core) == 3 or (len(labels) >= 4 and len(core) >= 2)

    @staticmethod
    def is_guild_shop(v):
        return (v.has("公會成員商店", area=(.16, .18, .28, .27), contains=False)
                and v.has("管理員商店", area=(.28, .18, .41, .27), contains=False)
                and not v.has("購買商品", "REWARD", "通知", area=CENTER, contains=False))

    @staticmethod
    def page_name(v):
        if Engine.is_menu(v):
            return "四格選單"
        if Engine.is_lobby(v):
            return "大廳"
        if Engine.is_guild_shop(v):
            return "公會商店"
        labels = ("限時據點", "燭光廣場", "探索委託", "討伐委託", "星際迴廊",
                  "策略戰", "信件", "好友", "地區派遣", "啟示錄商店", "付費商店", "公會")
        matches = [s for s in labels if v.has(s, area=(.07, .015, .38, .13), contains=False)]
        return matches[0] if len(matches) == 1 else "其他頁面"

    def close(self, area=(.75, .01, .99, .14), *, light_min=200):
        v = self.see()
        self.click(v.close_icon(area, light_min=light_min))

    @staticmethod
    def purchase_quantity_dialog(v):
        """Recognize the observed shop quantity modal before using its controls."""
        if v.has("REWARD", "LEVELUP", "通知", area=CENTER, contains=False):
            return False
        fields = (("購買商品", PURCHASE_TITLE_AREA, False),
                  ("每日購買", (.23, .55, .35, .64), True),
                  ("單件價格", (.32, .63, .50, .73), True),
                  ("總購買價格", (.44, .63, .64, .73), True),
                  ("購買", (.42, .69, .58, .78), False))
        return all(len(v.find(label, area=area, contains=contains)) == 1
                   for label, area, contains in fields)

    def close_purchase_quantity_dialog(self):
        """Close a confirmed quantity modal once, then verify navigation is safe."""
        previous, stable, clear, submitted = None, 0, 0, False
        for _ in range(30):
            v = self.see()
            overlay = v.has("購買商品", "單件價格", "總購買價格", "確認", "取消",
                            "跳過戰鬥", "刷新對戰列表", "緊急支援", "REWARD", "LEVELUP",
                            area=CENTER, contains=True)
            ready = not overlay and self.page_name(v) != "其他頁面"
            clear = clear + 1 if ready else 0
            if clear >= 3:
                return
            token = None
            if not submitted and self.purchase_quantity_dialog(v):
                # If a cancel variant appears, let menu use its existing path.
                if v.has("取消", area=CENTER, contains=False):
                    return
                try:
                    token = v.close_icon((.74, .19, .836, .29))
                except NeedsReview:
                    pass
            key = (round(token.cx, 2), round(token.cy, 2)) if token else None
            stable = stable + 1 if key is not None and key == previous else int(key is not None)
            previous = key
            if stable >= 3 and not submitted:
                self.click(token)
                submitted = True
                previous, stable = None, 0
            self.task.sleep(.4)
        raise NeedsReview("購買商品視窗關閉後尚未確認返回頁面，未重複點擊" if submitted else
                          "購買商品視窗或關閉叉叉尚未穩定，未點擊")

    def event_menu_available(self, v):
        for attempt in range(3):
            if not self.is_menu(v):
                raise NeedsReview("事件入口檢查時四格選單已改變")
            event = v.one("事件", area=(.82, .35, .92, .44))
            state = v.menu_tile_state(event)
            if state is True:
                return True
            # Other white tiles rule out a globally darkened/loading menu.
            neighbors = [v.one(label, area=(.52, .2, .84, .44), required=False)
                         for label in ("付費商店", "燭光廣場", "聖鎧")]
            if (state is not False or sum(t is not None and v.menu_tile_state(t) is True
                                         for t in neighbors) < 2):
                raise NeedsReview("事件入口狀態不明確，未判定為活動未開放")
            if attempt < 2:
                self.task.sleep(.4)
                v = self.see()
        return False

    def menu(self, destination, *, arrived=None):
        self.rewards()
        for _ in range(5):
            v = self.see()
            # A quantity modal may leave the shop's menu icon visible behind it.
            # Its observed variant has an X rather than a cancel button.
            if self.purchase_quantity_dialog(v):
                if v.has("取消", area=CENTER, contains=False):
                    self.tap("取消", area=CENTER)
                else:
                    self.close_purchase_quantity_dialog()
                continue
            if self.is_guild_shop(v):
                self.click(v.close_icon(GUILD_SHOP_CLOSE_AREA))
                continue
            if arrived is not None and arrived(v):
                self.navigate_checked(destination, lambda _: None, arrived)
                return
            if self.is_menu(v):
                if arrived is not None:
                    self.navigate_checked(destination,
                                          lambda frame: self.menu_navigation_target(frame, destination),
                                          arrived)
                    return
                if destination == "事件" and not self.event_menu_available(v):
                    return False
                if destination == "好友":
                    # Handshake icon in the verified menu's right-hand rail.
                    token = Text("好友入口", .935, .418, .01, .015)
                elif destination == "通行證":
                    area = (.39, .1, .52, .45)
                    hits = [t for t in v.within(area)
                            if (norm("支援通行證") in t.key
                                or t.key == norm(SPECIAL_PASS)
                                or re.fullmatch(r"作战突破路条VOL\.?[0-9]+", t.key))]
                    if len(hits) != 1:
                        raise NeedsReview("四格選單通行證入口名稱不完整或不唯一，未點擊")
                    token = hits[0]
                else:
                    area = (.52, .20, .94, .86)
                    hits = v.find(destination, area=area, contains=False)
                    if len(hits) > 1:
                        raise NeedsReview(f'四格選單「{destination}」有多個候選，未點擊')
                    token = hits[0] if hits else self.reread_claim_button(v, area, (destination,))
                    if token is None:
                        raise NeedsReview(f'四格選單「{destination}」局部重讀仍未辨識完整')
                self.click(token)
                self.rewards()
                current = self.see()
                if self.is_menu(current):
                    at_destination = current.has(destination, area=(.07, .015, .38, .13), contains=False)
                    if not at_destination and destination == "事件":
                        # The adjacent help icon can merge into the heading as
                        # "事件?". Re-read only the observed heading text, not
                        # the menu tile; retain exact, unique label matching.
                        at_destination = self.reread_claim_button(
                            current, (.123, .035, .168, .095), ("事件",)) is not None
                    if at_destination:
                        self.click(Text("關閉已在目的地的選單", .27, .36, .01, .01))
                return
            icon = v.menu_icon()
            if icon:
                self.click(icon)
                continue
            recover_event = getattr(self, "recover_menu_from_event_home", None)
            if recover_event is not None and recover_event(v):
                continue
            # Nested overlays must be closed, not clicked through.
            if v.has("購買商品", "跳過戰鬥", "刷新對戰列表", "緊急支援", area=CENTER, contains=False):
                self.tap("取消", area=CENTER)
                continue
            regions = [(.73, .16, .89, .32), (.72, .01, .99, .13)]
            closed = False
            for region in regions:
                try:
                    x = v.close_icon(region)
                except NeedsReview:
                    continue
                self.click(x)
                closed = True
                break
            if not closed:
                raise NeedsReview(f"無法找到前往「{destination}」的四格選單或關閉圖示")
        raise NeedsReview(f"前往「{destination}」的導航超過上限")

    def menu_navigation_target(self, v, destination):
        if not self.is_menu(v):
            return None
        if v.has(destination, area=(.07, .015, .38, .13), contains=False):
            return Text("關閉已在目的地的選單", .27, .36, .01, .01)
        area = (.52, .20, .94, .86)
        hits = v.find(destination, area=area, contains=False)
        if len(hits) > 1:
            raise NeedsReview(f'四格選單「{destination}」有多個候選，未點擊')
        token = hits[0] if hits else self.reread_claim_button(v, area, (destination,))
        return token if token and v.menu_tile_state(token) is True else None

    def plaza(self, destination):
        title_area = (.07, .015, .38, .13)
        v = self.see()
        if v.has(destination, area=title_area):
            if self.is_menu(v):
                self.click(Text("關閉四格選單", .27, .36, .01, .01))
                self.expect(destination, area=title_area, seconds=15)
            return
        # A completed sweep leaves the stage detail open. Those pages have a
        # verified back arrow, while the four-square shortcut may be absent or
        # missed by vision. Return through the known hierarchy first.
        stage_names = ("城市巡邏", "據點調查", "遺跡探索",
                       "扭曲的情感", "酷寒襲擊", "被遺忘的誓言")
        for _ in range(3):
            if self.is_menu(v) or not v.has("探索委託", "討伐委託", *stage_names,
                                           area=title_area, contains=False):
                break
            if v.has("掃蕩次數", "購買商品", "確認", "取消", area=CENTER, contains=False):
                break
            detail = (v.has(*stage_names, area=(.07, .50, .28, .80), contains=False)
                      and v.has("掃蕩戰鬥", area=BOTTOM, contains=False))
            overview = any(all(v.has(name, area=(.54, .25, .85, .86), contains=False)
                               for name in group)
                           for group in (stage_names[:3], stage_names[3:]))
            if not (detail or overview):
                break
            self.click(Text("返回燭光廣場上一層", .038, .055, .01, .025))
            v = self.see()
        if not v.has("燭光廣場", area=title_area):
            self.menu("燭光廣場")
        # Navigation may return while the loading animation is still visible.
        end = time.monotonic() + 15
        while True:
            if time.monotonic() >= end:
                raise NeedsReview(f"燭光廣場載入後仍未找到入口：{destination}")
            v = self.see()
            if self.is_menu(v):
                self.click(Text("關閉四格選單", .27, .36, .01, .01))
                continue
            if v.has(destination, area=title_area):
                return
            if v.has("燭光廣場", area=title_area):
                targets = v.find(destination, area=(.35, .18, .98, .95))
                if len(targets) > 1:
                    raise NeedsReview(f"燭光廣場的 {destination} 有多個候選")
                if len(targets) == 1:
                    self.click(targets[0])
                    self.expect(destination, area=title_area, seconds=15)
                    return
            elif v.has("探索委託", "討伐委託", "城市巡邏", "據點調查", "遺跡探索",
                       "扭曲的情感", "酷寒襲擊", "被遺忘的誓言", area=title_area):
                self.click(Text("返回上一層", .038, .055, .01, .025))
            if time.monotonic() >= end:
                raise NeedsReview(f"燭光廣場載入後仍未找到入口：{destination}")
            self.task.sleep(.4)

    def confirm(self, title, body=None):
        v = self.expect(title, area=CENTER)
        if body and not v.has(body, area=CENTER):
            raise NeedsReview(f"{title} 確認框內容不符")
        self.tap("確認", area=CENTER)

    @staticmethod
    def claim_button(v, labels=("一鍵領取",), required=False):
        # At 900p the download icon merges as punctuation or the kana 'と'.
        # Only allow a symbol prefix and an exact label at the end, no prose.
        hits = []
        for token in v.within(BOTTOM):
            for label in labels:
                key = norm(label)
                if token.key.endswith(key):
                    prefix = token.key[:-len(key)]
                    if not prefix or re.fullmatch(r"(?:[^\w]|と)+", prefix):
                        hits.append(token)
                        break
        if len(hits) == 1:
            return hits[0]
        if (not hits and labels == ("一鍵領取",)
                and v.has("信件", area=(.035, .02, .16, .12), contains=False)
                and v.has("已到的信件", area=(.5, .86, .65, .95))):
            # 900p can lose the first stroke on this specific mail footer.
            # Require the mailbox title and received-count footer together.
            missed = v.find("鍵領取", area=(.22, .86, .35, .95), contains=False)
            if len(missed) == 1:
                return missed[0]
        if required:
            raise NeedsReview(f"一鍵領取按鈕辨識不明確：{[t.text for t in hits]}")
        return None

    def reread_claim_button(self, v, area, labels=("一鍵領取",), threshold=.9, *, scale=3):
        """Caller must establish the page and supply its observed button ROI."""
        import cv2
        patch = v.crop(area)
        if not patch.size:
            return None
        large = cv2.resize(patch, None, fx=scale, fy=scale)
        h, w = v.frame.shape[:2]
        for contrasted in (False, True):
            image = large
            if contrasted:
                gray = cv2.cvtColor(large, cv2.COLOR_BGR2GRAY)
                image = cv2.cvtColor(cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX), cv2.COLOR_GRAY2BGR)
            local = View(image, self.task.ocr(frame=image, threshold=threshold))
            hits = local.find(*labels, contains=False)
            if len(hits) > 1:
                raise NeedsReview("一鍵領取局部重讀有多個候選，未點擊")
            if hits:
                t = hits[0]
                ih, iw = image.shape[:2]
                return Text(t.text, (int(w*area[0])+t.x*iw/scale)/w,
                            (int(h*area[1])+t.y*ih/scale)/h, t.w*iw/scale/w, t.h*ih/scale/h)
        return None

    @staticmethod
    def support_pass_tabs(v):
        return all(v.has(name, area=(.03, .18, .17, .48), contains=False) for name in SUPPORT_PASSES)

    @staticmethod
    def special_pass_page(v):
        return (v.has("特別通行證", area=PASS_CATEGORIES, contains=False)
                and v.has(SPECIAL_PASS, area=(.03, .16, .17, .26), contains=False)
                and v.has(SPECIAL_PASS, area=(.27, .20, .65, .33), contains=False))

    def resolve_claim_button(self, v, labels=("一鍵領取",)):
        if (labels == ("一鍵領取",)
                and v.has("公會任務", area=(.15, .18, .28, .26), contains=False)
                and v.has("公會任務點數", area=(.18, .72, .30, .79), contains=False)):
            # The gray guild footer merges its download icon into the label.
            # Keep OCR geometry stable by reading only the observed text ROI.
            return self.reread_claim_button(v, (.77, .755, .833, .80), labels)
        if labels == ("任務一鍵領取",):
            # At 900p the disabled label's OCR box alternates between the
            # download icon + text and text alone, preventing stable geometry.
            # Re-read the same text-only region on the verified pass page.
            if not (self.support_pass_tabs(v) or self.special_pass_page(v)):
                return None
            return self.reread_claim_button(v, (.065, .90, .155, .96), labels)
        token = self.claim_button(v, labels)
        if token is not None:
            return token
        # Scope fallback to an actual footer candidate; no screen-wide fuzzy
        # match or invented coordinate. Dispatch/events supply stricter ROIs.
        candidates = [t for t in v.within(BOTTOM)
                      if t.key.endswith(norm("鍵領取")) and len(t.key) <= 9]
        if len(candidates) == 1:
            t = candidates[0]
            return self.reread_claim_button(v, v.around(t, t.w/2+.02, t.h+.015), labels)
        return None

    def wait_claim_ready(self, resolver, description="未辨識到一鍵領取按鈕，不能確認獎勵已領完",
                         *, wait_for_disable_or_reward=False):
        previous = None
        stable = 0
        remaining = 30
        while remaining:
            remaining -= 1
            v = self.see()
            reward = v.has("REWARD", area=CENTER, contains=False)
            if reward or self.pass_level_up(v):
                self.rewards(require_reward=True, return_when=lambda screen: resolver(screen) is not None)
                if wait_for_disable_or_reward and reward:
                    # A late reward proves this submission, even if new gifts
                    # arrived. Give the returned page a full stability check.
                    wait_for_disable_or_reward = False
                    remaining = 30
                stable = 0
                continue
            token = resolver(v)
            if token is not None:
                state = (v.enabled(token), round(token.cx, 2), round(token.cy, 2))
                stable = stable+1 if state == previous else 1
                previous = state
                # Allow the points claim to appear after a temporarily gray
                # task button. Missing text is never a disabled-state signal.
                enabled = state[0]
                if not enabled and stable >= 5:
                    return v, token
                if enabled and stable >= 3 and not wait_for_disable_or_reward:
                    return v, token
            else:
                previous = None
                stable = 0
            self.task.sleep(.4)
        raise NeedsReview(description)

    @staticmethod
    def claim_signature(v):
        mission_side = v.has("每日任務", "每週任務", area=(.02, .10, .19, .28), contains=False)
        mission_kinds = [kind for kind in ("每日", "每週")
                         for _ in v.find(kind+"任務點數", area=(.26, .83, .41, .93), contains=False)]
        if mission_side:
            # Both sidebar tabs stay visible. Only the unique footer identifies
            # the current tab; chest digits and unfinished rows may flicker.
            if len(mission_kinds) != 1 or v.has("REWARD", "LEVELUP", "確認", "取消",
                                              area=CENTER, contains=False):
                return None
            kind = mission_kinds[0]
            if not v.has(kind+"任務", area=(.02, .10, .19, .28), contains=False):
                return None
            label = "已獲得全部"+kind+"獎勵"
            if v.has(label, area=(.36, .30, .85, .70)):
                return (norm(label),)
            points = [t.key for t in v.within((.275, .885, .325, .94)) if t.key.isdecimal()]
            key = "mission_daily_points" if kind == "每日" else "mission_weekly_points"
            return (key, points[0]) if len(points) == 1 else None
        # Empty task lists have an explicit completion sentence. Point boxes
        # still glow and remain claimable, so ignore their flickering tiny OCR
        # only for this transition; claim_all rechecks the button afterwards.
        event_modal = v.has("每日任務", "特殊任務", area=(.36, .20, .59, .30), contains=False)
        if event_modal:
            for label in ("已獲得全部每日獎勵", "已獲得全部每週獎勵"):
                if v.has(label, area=(.36, .30, .85, .70)):
                    return (norm(label),)
        if event_modal and v.has("每日任務點數", area=(.36, .70, .46, .745), contains=False):
            # A claimed daily task increases this fixed counter even when
            # unfinished tasks remain. Glowing chest digits, reward amounts,
            # scrolling rows and the resource bar are not stable evidence.
            points = [t.key for t in v.within((.37, .738, .425, .79)) if t.key.isdecimal()]
            return ("event_daily_points", points[0]) if len(points) == 1 else None
        # Ignore OCR box jitter, the resource bar, and countdowns: none prove
        # a claim succeeded. Button appearance is checked separately below.
        return tuple(sorted(t.key for t in v.items if t.cy > .18
                            and not re.search(r"\d+:\d{2}", t.key)))

    def wait_claim_change(self, before, resolver, allow_mail_confirmation=False):
        before_token = resolver(before)
        signature = (self.claim_signature(before),
                     before.enabled(before_token) if before_token is not None else None)
        previous = None
        stable = 0
        for _ in range(40):
            v = self.see()
            if allow_mail_confirmation and v.has("信件全部領取", area=CENTER):
                self.confirm("信件全部領取", "所有信件")
                allow_mail_confirmation = False
                continue
            if v.has("REWARD", area=CENTER, contains=False) or self.pass_level_up(v):
                self.rewards(require_reward=True)
                return
            token = resolver(v)
            current = (self.claim_signature(v), v.enabled(token) if token is not None else None)
            empty_mail = (v.has("信件", area=TOP, contains=False)
                          and v.has("沒有收到的信件"))
            comparable = signature[0] is not None and current[0] is not None
            if comparable and signature[0][0:1] == ("event_daily_points",):
                comparable = (current[0] == (norm("已獲得全部每日獎勵"),)
                              or (current[0][0:1] == ("event_daily_points",)
                                  and int(current[0][1]) >= int(signature[0][1])))
            if comparable and signature[0][0:1] in (("mission_daily_points",), ("mission_weekly_points",)):
                kind = "每日" if signature[0][0] == "mission_daily_points" else "每週"
                comparable = (current[0] == (norm("已獲得全部"+kind+"獎勵"),)
                              or (current[0][0:1] == signature[0][0:1]
                                  and int(current[0][1]) >= int(signature[0][1])))
            if comparable and current != signature and (token is not None or empty_mail):
                stable = stable+1 if current == previous else 1
                previous = current
                if stable >= 3:
                    return
            else:
                previous = None
                stable = 0
            self.task.sleep(.4)
        raise NeedsReview("一鍵領取後畫面沒有穩定更新，未重複送出")

    def claim_all(self, labels=("一鍵領取",), max_claims=4, require_button=False):
        return self.claim_until_disabled(lambda v: self.resolve_claim_button(v, labels),
                                         max_claims, empty_mail_ok=not require_button)

    def claim_until_disabled(self, resolver, max_claims, *, event=False, empty_mail_ok=False):
        # Observe once more at the submission limit. A final gray button
        # means success, and a missing button never authorizes another tap.
        for count in range(max_claims + 1):
            if event:
                v, token = self.wait_claim_ready(resolver, "活動任務尚未載入完整一鍵領取按鈕")
            else:
                self.rewards()
                if empty_mail_ok:
                    page = self.see()
                    if page.has("信件", area=TOP, contains=False) and page.has("沒有收到的信件"):
                        return count
                v, token = self.wait_claim_ready(resolver)
            if not v.enabled(token):
                return count
            if count == max_claims:
                raise NeedsReview("一鍵領取仍可用，超過正常次數")
            self.click(token)
            if event:
                self.task.move_relative(.70, .68)
                self.wait_claim_change(v, resolver)
            else:
                self.wait_claim_change(v, resolver, allow_mail_confirmation=True)

    @staticmethod
    def stage_label(token, stage):
        prefix = norm(stage)
        if not token.key.startswith(prefix):
            return False
        suffix = token.key[len(prefix):]
        # The full stage name identifies the label. OCR can turn its numeral
        # into punctuation (I -> |, !, 「); that is not evidence of a level.
        # Keep rejecting prose/other names, and read the card's number below.
        return len(suffix) <= 8 and all(
            char in "IVXLCDM0123456789|" or unicodedata.category(char).startswith("P")
            for char in suffix)

    def selected_stage_level(self, v, token, stage):
        headers = [t for t in v.within((.73, .14, .97, .34))
                   if self.stage_label(t, stage)]
        if len(headers) != 1 or not v.selected_stage_row(token):
            return None
        level = roman_value(headers[0].key[len(norm(stage)):])
        if level is not None and level > 0:
            return level
        area = (.295, token.cy-.04, .342, token.cy+.065)
        numbers = [int(t.key) for t in v.within(area) if t.key.isdecimal()]
        if not numbers:
            import cv2
            patch = v.crop(area)
            if not patch.size:
                return None
            boxes = self.task.ocr(frame=cv2.resize(patch, None, fx=2, fy=2), threshold=.8)
            numbers = [int(norm(b.name)) for b in boxes if norm(b.name).isdecimal()]
        return numbers[0] if len(numbers) == 1 and 1 <= numbers[0] <= 99 else None

    def select_sweep_stage(self, stage, dark_rows=False):
        # Try visible stage rows from highest downward. The enabled sweep button
        # is the game's own 3-star eligibility check, independent of star color.
        v = self.see()
        prefix = norm(stage)
        rows = []
        row_area = (.28, .14, .72, .95)
        for t in v.within(row_area):
            if self.stage_label(t, stage):
                level = roman_value(t.key[len(prefix):])
                if dark_rows or v.available_stage_row(t):
                    rows.append((level, t))
        if not rows:
            raise NeedsReview(f"未辨識到 {stage} 的關卡列")
        # Do not claim highest eligibility if the visible list isn't bounded by
        # a higher unavailable stage; the normal game view opens at progression.
        # Roman numerals can lose strokes in OCR (XIII -> XI). Screen order
        # and selected-row highlight are more reliable than sorting that OCR.
        for level, old in sorted(rows, key=lambda p: p[1].cy, reverse=True):
            v = self.see()
            nearby = [t for t in v.within(row_area)
                      if self.stage_label(t, stage) and abs(t.cy-old.cy) < .025]
            if len(nearby) != 1:
                raise NeedsReview("關卡列表位置已變化，未沿用舊座標")
            token = nearby[0]
            self.click(token)
            v = self.see()
            if not v.selected_stage_row(token):
                continue
            sweep = v.one("掃蕩戰鬥", area=BOTTOM, required=False)
            if sweep and v.enabled(sweep):
                selected = self.selected_stage_level(v, token, stage)
                if selected is None:
                    raise NeedsReview("未能確認所選可掃蕩關卡的難度")
                return selected
        raise NeedsReview("目前可見關卡沒有可用掃蕩；需檢查更低的滿星關卡")

    def sweep(self, stage, resource="ticket", maximum=3):
        v = self.see()
        count_area = (.4, 0, .96, .16)
        if resource != "stamina":
            top, amount = v.count(maximum, area=count_area, allow_overflow=resource == "timed")
            if amount[0] == 0:
                return "次數已用完"
        if resource == "timed":
            self.select_sweep_stage(stage, dark_rows=True)
        else:
            self.select_sweep_stage(stage)
        self.tap("掃蕩戰鬥", area=BOTTOM, enabled=True)
        self.expect("掃蕩次數", "開始掃蕩", area=BOTTOM)
        self.tap("MAX", area=(.7, .7, .98, 1))
        # The user chooses the game's MAX limit, confirmed by its gray button.
        # Quantity/cost OCR is deliberately not a prerequisite for submission.
        for _ in range(10):
            v = self.see()
            max_button = v.one("MAX", area=(.7, .7, .98, 1), required=False)
            button = v.one("開始掃蕩", area=(.7, .88, .98, 1), required=False)
            if (max_button and button and v.has("掃蕩次數", area=(.7, .7, .98, 1))
                    and v.max_is_gray(max_button)):
                break
            self.task.sleep(.3)
        else:
            raise NeedsReview("點擊 MAX 後未確認按鈕變灰；未開始掃蕩")
        if not v.enabled(button):
            return "資源不足或掃蕩不可用"
        self.click(button)
        self.expect("REWARD", "點擊以繼續", seconds=15)
        self.rewards(require_reward=True, return_when=lambda screen: self.sweep_page(screen, stage))
        return "已按 MAX 完成掃蕩並領取獎勵"

    @staticmethod
    def sweep_page(v, stage):
        """Recognize the settled stage, not its quantity panel or an overlay."""
        if (Engine.is_menu(v)
                or v.has("REWARD", "LEVELUP", "確認", "取消", area=CENTER, contains=False)
                or not v.has("掃蕩戰鬥", area=BOTTOM, contains=False)
                or v.has("開始掃蕩", "掃蕩次數", area=BOTTOM, contains=False)):
            return False
        return (v.has(stage, area=(.07, .50, .28, .80), contains=False)
                or any(Engine.stage_label(t, stage)
                       for t in v.within((.73, .14, .97, .34))))

    def strategy_skip_confirmation(self, v):
        if not (v.has("跳過戰鬥", area=(.25, .26, .38, .34))
                and v.has("確定要消耗1個聖鎧鑰匙", area=(.40, .50, .60, .55), contains=False)
                and v.one("取消", area=(.38, .64, .47, .73), required=False) is not None):
            return None
        if not v.has("跳過該場戰鬥嗎？", area=(.43, .55, .57, .60), contains=False):
            line = self.reread_claim_button(v, (.448, .549, .55, .584), ("跳過該場戰鬥嗎？",))
            if line is None:
                return None
        confirm = v.one("確認", area=(.53, .64, .62, .73), required=False)
        return confirm if confirm is not None and v.enabled(confirm) else None

    def confirm_strategy_skip(self):
        stable = 0
        for _ in range(20):
            v = self.see()
            confirm = self.strategy_skip_confirmation(v)
            stable = stable + 1 if confirm is not None else 0
            if stable >= 3:
                self.click(confirm)
                return
            self.task.sleep(.4)
        raise NeedsReview("策略戰跳過確認的 1 個聖鎧鑰匙與完整內文尚未穩定，未提交")

    def skip_battle(self, strategy=False, *, retry_entry=None):
        area = BOTTOM if strategy else FULL
        ready = self.expect("跳過戰鬥", area=area, seconds=12, required=retry_entry is None)
        if retry_entry is not None and ready is None:
            retry_entry()
            if self.expect("跳過戰鬥", area=area, seconds=12, required=False) is None:
                raise NeedsReview("策略戰重試進場後仍未出現跳過戰鬥")
        self.tap("跳過戰鬥", area=BOTTOM, enabled=True)
        if strategy:
            self.confirm_strategy_skip()
        else:
            self.confirm("跳過戰鬥", "確定要跳過")
        v = self.expect("VICTORY", "DEFEAT", seconds=30)
        won = v.has("VICTORY")
        self.rewards(wait_initial=True)
        return won

    def free_purchase(self):
        v = self.expect("購買商品", area=(.13, .16, .87, .90))
        price = v.field("總購買價格")
        if not is_free(price.text):
            self.tap("取消", area=CENTER, optional=True)
            raise NeedsReview("商品總價不是免費，已停止購買")
        self.tap("購買", area=(.3, .60, .8, .95), enabled=True)
        self.expect("REWARD", "點擊以繼續", seconds=10)
        self.rewards()
