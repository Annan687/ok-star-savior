"""Visual checks for event calendars."""
import cv2
import numpy as np

from .activity import ACTIVITIES
from .vision import CENTER, Text, norm


REPORT = "軌道搜索隊第3小隊現場報告簽到"
GOODBYE = "GoodBye，2026！特別簽到"
LAVISTA_TITLE = ACTIVITIES["lavista"]["name"]
LAVISTA = LAVISTA_TITLE + "簽到簿"
CHECKIN_GRIDS = {
    LAVISTA: tuple((1097, 88, y, 5) for y in (490, 598, 706)),
    REPORT: ((1057, 106, 650, 5),),
    GOODBYE: tuple((1046, 103.6, y, 5) for y in (388, 533, 679)),
    "靜待來年的回憶錄簽到簿": ((851, 100.7, 519, 7), (700, 100.5, 649, 8)),
    "盛宴之夢特別觀測簽到簿": ((1122, 113, 446, 3), (1065, 113, 626, 4)),
}


def calendar_footer(v):
    # HOT&NEW also lists the titles, but has no calendar reward disclaimer.
    return (v.has("簽到活動獎勵需親自領取", "活動獎勵需親自領取，未領取的獎勵",
                  area=(.54, .83, .98, .89))
            and not v.has("REWARD", "確認", "取消", "通知", "購買商品", area=CENTER, contains=False))


def lavista_caption(v):
    # The moving tab often has no "簽到" in view. The caption above the
    # first row stays fixed, but OCR varies the separators between words.
    def letters(text):
        return "".join(c for c in norm(text) if c.isalnum())

    return any(letters(t.text) == letters(LAVISTA_TITLE)
               for t in v.within((.69, .421, .92, .474)))


def calendar_page(v):
    return (v.has("簽到簿", "300日紀念")
            or (calendar_footer(v) and (v.has("簽到", area=(.03, .08, .96, .82))
                                        or lavista_caption(v))))


def december_checkin_tabs(v, reread=None):
    if not calendar_footer(v):
        return {}
    rail = (.035, .12, .225, .96)
    tabs = {}
    for name in CHECKIN_GRIDS:
        if name == LAVISTA and lavista_caption(v):
            # OCR can split the same scrolling label into several fragments.
            selected = [t for t in v.within(rail) if tab_frame(v, t)]
            if selected and max(t.cy for t in selected) - min(t.cy for t in selected) < .015:
                tabs[name] = selected[0]
            continue
        hits = v.find(name, area=rail, contains=False)
        if name == REPORT and not hits:
            # The rail scrolls through the title. A fragment locates a tab
            # only; require the fixed full caption before claiming a slot.
            hits = v.find("現場報告簽到", area=rail, contains=True)
            if not hits and v.has(REPORT, area=(.69, .50, .96, .57), contains=False):
                hits = [t for t in v.within(rail) if .10 < t.cy < .94 and tab_frame(v, t)]
        if name == GOODBYE and not hits:
            hits = [t for t in v.within(rail) if 'GOODBYE' in t.key and '2026' in t.key]
        if len(hits) == 1:
            tabs[name] = hits[0]
        elif not hits and reread is not None:
            # The gallery rail scrolls, and the compact login rail can split
            # a dimmed title. A fragment only locates the crop for an exact read.
            prefix = norm(name[:4])
            for token in v.within(rail):
                if not token.key.startswith(prefix):
                    continue
                area = (.038, token.cy-.023, .213, token.cy+.023)
                read = reread(v, area, (name,), scale=2)
                if read is not None:
                    tabs[name] = read
                    break
    return tabs


def tab_frame(v, tab):
    # Selected cards sit to the right of the inactive rail.
    edges = [v.crop((x, tab.cy-.065, x+.006, tab.cy-.025)) for x in (.052, .210)]
    return all(p.size and float((p.min(axis=2) > 210).mean(axis=0).max()) > .80
               for p in edges)


def december_selected_checkin(v, tabs):
    selected = [name for name, tab in tabs.items() if tab_frame(v, tab)]
    if len(selected) != 1:
        return None
    if selected[0] == LAVISTA and not lavista_caption(v):
        return None
    if selected[0] == REPORT and not v.has(REPORT, area=(.69, .50, .96, .57), contains=False):
        return None
    if selected[0] == GOODBYE and not v.has("特別簽到", area=(.66, .27, .96, .35)):
        return None
    return selected[0]


def blue_calendar_frame(crop, x, y):
    # Sample four narrow edges. The blue graphics inside future rewards
    # cannot satisfy this condition, even next to a highlighted card.
    for left, top, right, bottom, axis in (
            (-56, -65, -46, 65, 0), (46, -65, 56, 65, 0),
            (-40, -92, 40, -80, 1), (-40, 81, 40, 93, 1)):
        patch = crop(x, y, left, top, right, bottom)
        if not patch.size:
            return False
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        blue = cv2.inRange(hsv, (104, 80, 160), (133, 255, 255))
        if (blue > 0).mean(axis=axis).max() < .80:
            return False
    return True


def lavista_highlight(crop, x, y):
    # A light background also surrounds locked cards. Look for the lit
    # wooden strip under the item as well as the slanted white outline.
    blue, green, red = cv2.split(crop(x, y, -27, 29, 5, 36))
    wood = ((red > 157) & (red < 230) & (green > 119) & (blue > 100)
            & (cv2.subtract(red, blue) > 25))
    if wood.mean() < .55:
        return False
    for a, b, c, d, axis in ((-45, -2, -30, 32, 1), (30, -2, 45, 32, 1),
                             (-24, 37, 24, 50, 0)):
        edge = crop(x, y, a, b, c, d)
        if (edge.min(axis=2).max(axis=axis) > 202).mean() < .78:
            return False
    return True


def december_checkin_rewards(v, name):
    """Return clickable slots, using only the observed highlight colors."""
    def crop(x, y, left, top, right, bottom):
        return v.crop(((x+left)/1600, (y+top)/900, (x+right)/1600, (y+bottom)/900))

    rewards = []
    for first_x, gap, y, count in CHECKIN_GRIDS[name]:
        for slot in range(count):
            x = first_x + slot*gap
            if name == LAVISTA:
                available = lavista_highlight(crop, x, y)
            elif name == REPORT:
                available = blue_calendar_frame(crop, x, y)
            elif name == GOODBYE:
                header = cv2.cvtColor(crop(x, y, -36, -51, 36, -29), cv2.COLOR_BGR2HSV)
                gold = cv2.inRange(header, (15, 65, 205), (36, 255, 255))
                borders = [crop(x, y, dx-3, -48, dx+4, 48) for dx in (-47, 47)]
                available = ((gold > 0).mean() > .62
                             and all((p.min(axis=2) > 205).mean(axis=0).max() > .82 for p in borders)
                             and not v.has("COMPLETE", area=((x-47)/1600, (y-23)/900,
                                                              (x+47)/1600, (y+23)/900)))
            elif name == "靜待來年的回憶錄簽到簿":
                # Compare the glow on either side of the arch's top star.
                # It reaches both sides here even when a shoulder is dark.
                sides = [crop(x, y, a, -44, b, -33) for a, b in ((-34, -13), (13, 34))]
                available = all(p.size and float((p.min(axis=2) > 172).mean()) > .24
                                for p in sides)
            else:
                # The top of the claimable card turns gold. Sample away
                # from the reward icon and day number.
                patch = crop(x, y, -22, -30, 22, -16)
                hue, saturation, value = cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
                gold = ((hue >= 10) & (hue <= 39) & (saturation > 52) & (value >= 190))
                available = float(gold.mean()) > .80
            if available:
                rewards.append(Text("活動簽到可領獎勵", x/1600, y/900, 0, 0))
    return rewards
