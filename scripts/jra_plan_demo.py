"""Local replay of archived TOKYO12R JSON. Never fetch race data or publish."""
import datetime as dt
import json
import re
import sys
from pathlib import Path
from unittest.mock import patch

import jra_site_updater as site


def settle(race, sections):
    lookup = site.pick_lookup(race.picks)
    returned = 0
    for section in sections:
        kind = site.section_payout_type(section["label"])
        if not site.payout_for_type(race.payouts, kind):
            raise ValueError(f"払戻未確定: {race.venue} {race.race_no}R {kind}")
        for ticket in section["tickets"]:
            numbers = tuple(lookup[mark].horse_number for mark in ticket)
            hits = site.payouts_for_ticket(race.payouts, kind, numbers)
            if hits:
                returned += int(re.sub(r"[,円\s]", "", hits[0].amount))
    return site.plan_cost(sections), returned


def summary(label, rows):
    stake = sum(s for s, _ in rows)
    returned = sum(r for _, r in rows)
    roi = f"{returned / stake:.1%}" if stake else "—"
    return (f'<div><b>{label}</b><span>{sum(s > 0 for s, _ in rows)}R</span>'
            f'<span>投資 {stake:,}円</span><span>払戻 {returned:,}円</span>'
            f'<span>収支 {returned-stake:+,}円</span><strong>{roi}</strong></div>')


def replay(paths, out):
    days = {dt.date.fromisoformat(json.loads(p.read_text(encoding="utf-8"))["date"]): p for p in paths}
    site.write_assets(out)
    links = "".join(f'<a href="index{d:%Y%m%d}.html">{d:%m/%d}</a>' for d in days)
    totals = [[], [], []]
    for day, path in sorted(days.items()):
        races, _ = site.load_public_payload(path, day)
        original = json.loads(path.read_text(encoding="utf-8"))["races"]
        if not races or any(r.result_status != "確定" for r in races):
            raise ValueError("全レース確定後のデータが必要です")
        plans = [site.choose_plan(r.picks)[1] for r in races]
        for race in races:
            race.saved_plan = None
        new = [settle(r, plan) for r, plan in zip(races, plans)]
        first = [settle(r, site.choose_plan(r.picks, revision=1)[1]) for r in races]
        old = [settle(r, data["bets"]) for r, data in zip(races, original)]
        for total, daily in zip(totals, (new, first, old)):
            total.extend(daily)
        key = day.strftime("%Y%m%d")
        stats = (f'<section class="replay"><h2>仮想収支　{day:%m/%d}　全{len(races)}R・見 {new.count((0,0))}R</h2>'
                 + summary("Rev.2", new) + summary("初版", first) + summary("公開時", old)
                 + '<small>各点100円・返還を除く。初版の結果を踏まえた同一データでの再試算。事前オッズは未反映です。</small></section>')
        print(day, re.sub("<[^>]+>", " ", stats))
        args = (day.strftime("%Y/%m/%d"), key, races, "DEMO Rev.2")
        with patch.object(site, "PLAN_START", day):
            for name, render in [("index", site.render_index), ("result", site.render_results), ("scores", site.render_scores)]:
                page = render(*args).replace(site.GOOGLE_ANALYTICS_SCRIPT, "").replace(site.ADSENSE_SCRIPT, "")
                page = page.replace('href="/"', f'href="index{key}.html"').replace('href="https://tokyo12r.byzin.win/"', f'href="index{key}.html"')
                page = page.replace('href="/', 'href="').replace('src="/', 'src="')
                page = page.replace("<nav>", "<nav>" + links).replace("<main>", "<main>" + stats)
                page = page.replace("</head>", """<style>
                .replay {padding:14px 0;color:var(--deep)}
                .replay h2 {font-size:16px;margin:0 0 8px}
                .replay div {display:grid;grid-template-columns:repeat(6,1fr);gap:6px;padding:8px;background:white;font-size:14px}
                .replay div:first-of-type {background:#dff2e6}
                .replay small {display:block;margin-top:6px;color:var(--muted)}
                @media(max-width:900px){.replay div{grid-template-columns:repeat(2,1fr);font-size:12px}}
                </style></head>""")
                (out / f"{name}{key}.html").write_text(page, encoding="utf-8")
    for label, rows in zip(("Rev.2", "初版", "公開時"), totals):
        print(re.sub("<[^>]+>", " ", summary(label, rows)))


if __name__ == "__main__":
    replay([Path(p) for p in sys.argv[1:]], Path(__file__).resolve().parents[1] / "var" / "plan_demo_rev2")
