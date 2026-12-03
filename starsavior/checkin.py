"""Visual checks for the December event calendars."""
import cv2
import numpy as np

from .vision import CENTER, Text, norm


CHECKIN_GRIDS = {
    "靜待來年的回憶錄簽到簿": ((851, 100.7, 519, 7), (700, 100.5, 649, 8)),
    "盛宴之夢特別觀測簽到簿": ((1122, 113, 446, 3), (1065, 113, 626, 4)),
}


def december_checkin_tabs(v, reread=None):
    # This footer belongs to a calendar, not the expanded HOT&NEW list
    # which can show both of the same titles.
    if (not v.has("簽到活動獎勵需親自領取", "活動獎勵需親自領取，未領取的獎勵",
                  area=(.54, .83, .98, .89))
            or v.has("REWARD", "確認", "取消", area=CENTER, contains=False)):
        return {}
    rail = (.035, .12, .225, .96)
    tabs = {}
    for name in CHECKIN_GRIDS:
        hits = v.find(name, area=rail, contains=False)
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


def december_selected_checkin(v, tabs):
    selected = []
    for name, tab in tabs.items():
        # The selected sidebar card sits farther right and has a white
        # vertical frame on each side, regardless of its scroll position.
        edges = [v.crop((x, tab.cy-.065, x+.006, tab.cy-.025))
                 for x in (.052, .210)]
        if all(p.size and float((p.min(axis=2) > 210).mean(axis=0).max()) > .80
               for p in edges):
            selected.append(name)
    return selected[0] if len(selected) == 1 else None


def december_checkin_rewards(v, name):
    """Return clickable slots, using only the observed highlight colors."""
    def crop(x, y, left, top, right, bottom):
        return v.crop(((x+left)/1600, (y+top)/900, (x+right)/1600, (y+bottom)/900))

    rewards = []
    for first_x, gap, y, count in CHECKIN_GRIDS[name]:
        for slot in range(count):
            x = first_x + slot*gap
            if name == "靜待來年的回憶錄簽到簿":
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
