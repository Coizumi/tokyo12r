#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import re
import shutil
import time
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urljoin, urlparse
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

BASE_URL = "https://www.jra.go.jp"
ACCESS_D_URL = f"{BASE_URL}/JRADB/accessD.html"
ACCESS_S_URL = f"{BASE_URL}/JRADB/accessS.html"
JST = ZoneInfo("Asia/Tokyo")
SITE_TITLE = "TOKYO12R by ZIN"
USER_AGENT = "TOKYO12R-by-ZIN/0.1 (+official-source-check)"
BANNER_ASSET_NAME = "tokyo12r-paddock-banner.jpg"
MARKS = ["◎", "○", "▲", "△", "☆"]
RECENT_WEIGHTS = [1.0, 0.95, 0.90, 0.85]
DAM_SIRE_BONUS_WEIGHT = 0.35
MUDDY_SIRE_MAX_BONUS = 1.8
MUDDY_SIRE_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "muddy_sire_bonus.json"
LEFT_TURN_VENUES = frozenset({"東京", "中京", "新潟"})
RIGHT_TURN_VENUES = frozenset({"札幌", "函館", "福島", "中山", "京都", "阪神", "小倉"})
TIME_WEIGHT = 0.15
TIME_BLEND_NOTE = "走破時計を加味した総合指数"
MIN_TIME_PAR_RACES = 5
TIME_PAR_DIR = Path(__file__).resolve().parent.parent / "var"
TIME_GOING_GROUPS = {"良": "firm", "稍重": "firm", "重": "wet", "不良": "wet"}
TIME_SURFACES = {"芝": "turf", "ダート": "dirt", "ダ": "dirt"}
TIME_PAST_HEADER = re.compile(
    r"^(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(?:\d+回\s*)?("
    + "|".join(sorted(LEFT_TURN_VENUES | RIGHT_TURN_VENUES)) + r")(?:\s|$)"
)
TIME_PAST_CLOCK = re.compile(
    r"(?<![\d,])(?:(\d[\d,]{2,4})\s*(?:m\s*)?(芝|ダート|ダ)(?!ダ)|"
    r"(芝|ダート|ダ)\s*(\d[\d,]{2,4})\s*(?:m\s*)?)\s*"
    r"(?:(\d+):)?([0-5]?\d\.\d)\s*(稍重|不良|良|重)(?=\s|$)"
)
TURN_DIRECTION_MIN_TARGET_STARTS = 2
TURN_DIRECTION_MIN_OPPOSITE_STARTS = 1
TURN_DIRECTION_MAX_BONUS = 2.5
TURN_DIRECTION_MAX_PENALTY = 3.5
STANDARD_MARK_RULES_V2_START = dt.date(2026, 8, 2)
BET_RULES_V3_START = dt.date(2026, 8, 8)
BET_RULES_V4_START = dt.date(2026, 8, 15)
EXACTA_START = dt.date(2026, 12, 13)
PLAN_START = dt.date(2026, 12, 19)
CLASS_WEIGHT_BONUS_RULES = [
    ("GI", r"\bG(?:I|1)\b", 0.60),
    ("GII", r"\bG(?:II|2)\b", 0.50),
    ("Jpn1", r"\bJPN(?:I|1)\b", 0.45),
    ("GIII", r"\bG(?:III|3)\b", 0.40),
    ("OP or Listed", r"\bOP\b|オープン|\bLISTED\b|リステッド|\(L\)", 0.30),
    ("3勝", r"3勝|1600万", 0.22),
    ("Jpn2", r"\bJPN(?:II|2)\b", 0.18),
    ("2勝", r"2勝|1000万", 0.12),
    ("Jpn3", r"\bJPN(?:III|3)\b", 0.08),
]
GRADE_RACE_PATTERN = r"\bG(?:III|II|I|3|2|1)\b"
LOWER_CLASS_PATTERNS = (r"3勝|1600万", r"2勝|1000万")
GOOGLE_ANALYTICS_SCRIPT = """  <script async src="https://www.googletagmanager.com/gtag/js?id=G-TG6LR51391"></script>
  <script>
    window.dataLayer = window.dataLayer || [];
    function gtag(){dataLayer.push(arguments);}
    gtag('js', new Date());
    gtag('config', 'G-TG6LR51391');
  </script>"""
ADSENSE_SCRIPT = """  <script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-6637962622384846"
     crossorigin="anonymous"></script>"""
SITE_CSS_VERSION = "20261219-plan-r2"


@dataclass
class InternalHorse:
    number: str
    name: str
    frame_number: str = ""
    popularity_rank: int | None = None
    sex_age: str = ""
    jockey: str = ""
    record: str = ""
    prize_yen: int = 0
    sire_name: str = ""
    dam_sire_name: str = ""
    past_texts: list[str] = field(default_factory=list)
    score: float = 0.0
    sire_fit_score: float = 50.0
    class_rank_bonus: float = 0.0
    course_bias_score: float = 0.0
    turn_direction_bias_score: float = 0.0
    muddy_sire_bonus: float = 0.0


@dataclass
class PublicPick:
    mark: str
    name: str
    popularity_rank: int | None
    popularity_status: str
    score: float
    note: str
    horse_number: str = ""
    sire_name: str = ""
    dam_sire_name: str = ""


@dataclass
class PublicRunner:
    number: str
    name: str
    popularity_rank: int | None
    sire_name: str
    dam_sire_name: str
    score: float = 0.0


@dataclass
class PublicResultRow:
    rank: str
    horse_number: str
    horse_name: str


@dataclass
class PublicPayout:
    bet_type: str
    combination: str
    amount: str


@dataclass
class PublicRace:
    venue: str
    race_no: int
    start_time: str
    title: str
    course: str
    official_url: str
    going: str = ""
    result_url: str = ""
    odds_status: str = "中間"
    picks: list[PublicPick] = field(default_factory=list)
    runners: list[PublicRunner] = field(default_factory=list)
    result_status: str = "未確定"
    result_rows: list[PublicResultRow] = field(default_factory=list)
    payouts: list[PublicPayout] = field(default_factory=list)
    saved_plan: tuple[str, list[dict]] | None = None


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def jra_post(cname: str) -> str:
    body = f"cname={cname}".encode("ascii")
    last_error: Exception | None = None
    for attempt in range(5):
        request = Request(
            ACCESS_D_URL,
            data=body,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": f"{BASE_URL}/keiba/",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                raw = response.read()
            return raw.decode("shift_jis", errors="replace")
        except HTTPError as exc:
            last_error = exc
            if exc.code not in {429, 500, 502, 503, 504}:
                raise
        except URLError as exc:
            last_error = exc
        time.sleep(1.5 * (attempt + 1))
    assert last_error is not None
    raise last_error


def extract_cname(href: str) -> str:
    if not href:
        return ""
    parsed = urlparse(urljoin(BASE_URL, href))
    return parse_qs(parsed.query).get("CNAME", [""])[0]


def result_url_from_detail_cname(detail_cname: str) -> str:
    result_cname = detail_cname.replace("pw01dde", "pw01sde", 1)
    return f"{ACCESS_S_URL}?CNAME={result_cname}" if result_cname else ""


def race_display_label(race: PublicRace) -> str:
    venue = re.sub(r"^\d+回\s*", "", normalize_text(race.venue))
    venue = re.sub(r"\s*\d+日$", "", venue)
    return f"{venue}{race.race_no}R"


def race_anchor_id(race: PublicRace) -> str:
    venue_key = re.sub(r"[^0-9A-Za-z]+", "-", race.venue).strip("-").lower() or "race"
    venue_hash = sha256(race.venue.encode("utf-8")).hexdigest()[:8]
    return f"race-{venue_key}-{venue_hash}-{race.race_no:02d}r"


def fetch_meetings(target_date: dt.date) -> list[tuple[str, str]]:
    date_key = target_date.strftime("%Y%m%d")
    soup = BeautifulSoup(jra_post("pw01dli00/F3"), "html.parser")
    meetings: list[tuple[str, str]] = []
    seen: set[str] = set()
    for anchor in soup.find_all("a", onclick=True):
        onclick = anchor.get("onclick", "")
        match = re.search(r"doAction\('/JRADB/accessD\.html',\s*'([^']+)'\)", onclick)
        if not match:
            continue
        cname = match.group(1)
        if not cname.startswith("pw01drl") or date_key not in cname or cname in seen:
            continue
        text = normalize_text(anchor.get_text(" ", strip=True)).replace("馬番確定", "").strip()
        if text:
            meetings.append((text, cname))
            seen.add(cname)
    return meetings


def parse_race_list(venue: str, cname: str) -> list[PublicRace]:
    soup = BeautifulSoup(jra_post(cname), "html.parser")
    races: list[PublicRace] = []
    for row in soup.select("table tr"):
        link = row.select_one("td.syutsuba a[href*='CNAME='], th.race_num a[href*='CNAME=']")
        if not link:
            continue
        detail_cname = extract_cname(link.get("href", ""))
        if not detail_cname.startswith("pw01dde"):
            continue
        race_no = len(races) + 1
        img = row.select_one("th.race_num img[alt]")
        if img:
            no_match = re.search(r"(\d+)", img.get("alt", ""))
            if no_match:
                race_no = int(no_match.group(1))
        start_time = normalize_text(row.select_one("td.time").get_text(" ", strip=True) if row.select_one("td.time") else "")
        title_node = row.select_one("td.race_name")
        title = normalize_text(title_node.get_text(" ", strip=True) if title_node else "")
        grade_labels = (
            [normalize_text(image.get("alt", "")) for image in title_node.select("img[alt]")]
            if title_node is not None
            else []
        )
        grade_labels = [label for label in grade_labels if re.fullmatch(GRADE_RACE_PATTERN, normalize_race_class_text(label))]
        if grade_labels:
            title = normalize_text(f"{title} {' '.join(grade_labels)}")
        course = normalize_text(row.select_one("td.dist").get_text(" ", strip=True) if row.select_one("td.dist") else "")
        result_link = row.select_one("a[href*='accessS.html'][href*='CNAME=']")
        result_url = urljoin(BASE_URL, result_link.get("href", "")) if result_link else result_url_from_detail_cname(detail_cname)
        races.append(
            PublicRace(
                venue=venue,
                race_no=race_no,
                start_time=start_time,
                title=title or f"{race_no}R",
                course=course,
                official_url=f"{ACCESS_D_URL}?CNAME={detail_cname}",
                result_url=result_url,
            )
        )
    return races


def fetch_detail_html(official_url: str) -> str:
    cname = extract_cname(official_url)
    if not cname:
        return ""
    return jra_post(cname)


def fetch_horses_with_retry(race: PublicRace, attempts: int = 3, delay_seconds: float = 1.0) -> list[InternalHorse]:
    for attempt in range(attempts):
        detail_html = fetch_detail_html(race.official_url)
        horses = parse_horses(detail_html)
        if horses:
            race.going = parse_going_from_detail(detail_html, race.course)
            return horses
        if attempt + 1 < attempts:
            time.sleep(delay_seconds * (attempt + 1))
    raise RuntimeError(f"No runners parsed for {race.venue} {race.race_no}R: {race.official_url}")


def fetch_page(url: str) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": f"{BASE_URL}/keiba/",
        },
    )
    with urlopen(request, timeout=30) as response:
        raw = response.read()
        charset = response.headers.get_content_charset() or "shift_jis"
    return raw.decode(charset, errors="replace")


def fetch_result_html(result_url: str) -> str:
    if not result_url:
        return ""
    return fetch_page(result_url)


def parse_start_datetime(target_date: dt.date, start_time: str) -> dt.datetime | None:
    match = re.search(r"(\d{1,2})\D+(\d{2})", start_time or "")
    if not match:
        return None
    return dt.datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        int(match.group(1)),
        int(match.group(2)),
        tzinfo=JST,
    )


def odds_status_for_race(target_date: dt.date, start_time: str, now: dt.datetime | None = None) -> str:
    start_at = parse_start_datetime(target_date, start_time)
    if start_at is None:
        return "中間"
    current = now or dt.datetime.now(JST)
    return "確定" if current >= start_at else "中間"


def should_fetch_result(target_date: dt.date, start_time: str, now: dt.datetime | None = None) -> bool:
    start_at = parse_start_datetime(target_date, start_time)
    if start_at is None:
        return False
    current = now or dt.datetime.now(JST)
    return current >= start_at + dt.timedelta(minutes=20)


def yen_value(text: str) -> int:
    cleaned = text.replace(",", "")
    if "億" in cleaned:
        match = re.search(r"([\d.]+)億", cleaned)
        return int(float(match.group(1)) * 100_000_000) if match else 0
    match = re.search(r"([\d.]+)万", cleaned)
    return int(float(match.group(1)) * 10_000) if match else 0


def parse_course_condition(course: str) -> tuple[str, int | None]:
    surface = "芝" if "芝" in course else ""
    if "ダート" in course or re.search(r"\bダ\b", course):
        surface = "ダート"
    if "障害" in course:
        surface = "障害"
    distance_match = re.search(r"([\d,]+)\s*m", course)
    distance = int(distance_match.group(1).replace(",", "")) if distance_match else None
    return surface, distance


def parse_going_from_detail(detail_html: str, course: str) -> str:
    """Extract the announced going for the current race surface from its detail page."""
    surface, _distance = parse_course_condition(course)
    if surface not in {"芝", "ダート"}:
        return ""
    label = "芝" if surface == "芝" else r"(?:ダート|ダ)"
    text = normalize_text(html.unescape(re.sub(r"<[^>]+>", " ", detail_html)))
    match = re.search(rf"{label}\s*[：:]\s*(不良|稍重|重|良)", text)
    return match.group(1) if match else ""


def surface_axis(surface: str) -> int:
    if surface == "芝":
        return 100
    if surface == "ダート":
        return -100
    return 0


@lru_cache(maxsize=1)
def load_sire_rows() -> dict[str, tuple[int, int]]:
    path = Path(__file__).resolve().parent.parent / "data" / "Sire_data.csv"
    if not path.exists():
        return {}
    rows: dict[str, tuple[int, int]] = {}
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 3 or not parts[0]:
            continue
        try:
            rows[parts[0]] = (int(parts[1]), int(parts[2]))
        except ValueError:
            continue
    return rows


def lineage_fit_score(stallion_name: str, course: str) -> float:
    sire_rows = load_sire_rows()
    if not stallion_name or stallion_name not in sire_rows:
        return 50.0
    surface, distance = parse_course_condition(course)
    if distance is None:
        return 50.0
    sire_surface_axis, sire_distance = sire_rows[stallion_name]
    surface_fit = 1.0 - min(abs(sire_surface_axis - surface_axis(surface)), 200) / 200
    distance_fit = 1.0 - min(abs(sire_distance - distance), 600) / 600
    return round(max(0.0, min(100.0, (surface_fit * 0.55 + distance_fit * 0.45) * 100)), 3)


def sire_fit_score(sire_name: str, course: str, dam_sire_name: str = "") -> float:
    score = lineage_fit_score(sire_name, course)
    dam_sire_score = lineage_fit_score(dam_sire_name, course) if dam_sire_name else 50.0
    if dam_sire_score <= 50.0:
        return score
    return round(min(100.0, score + (dam_sire_score - 50.0) * DAM_SIRE_BONUS_WEIGHT), 3)


@lru_cache(maxsize=1)
def load_muddy_sire_bonus_data() -> dict[str, object]:
    try:
        data = json.loads(MUDDY_SIRE_DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def is_heavy_or_sloppy_going(going: str) -> bool:
    return "不良" in going or ("重" in going and "稍重" not in going)


def horse_sex(sex_age: str) -> str:
    if "牡" in sex_age:
        return "牡"
    if "牝" in sex_age:
        return "牝"
    return ""


def muddy_sire_bonus(sire_name: str, sex_age: str, race: PublicRace) -> float:
    surface, _distance = parse_course_condition(race.course)
    if not sire_name or surface not in {"芝", "ダート"} or not is_heavy_or_sloppy_going(race.going):
        return 0.0
    data = load_muddy_sire_bonus_data()
    eligible = data.get("eligible_sires", {})
    surface_sires = eligible.get(surface, {}) if isinstance(eligible, dict) else {}
    if not isinstance(surface_sires, dict):
        return 0.0
    names = set(surface_sires.get("all", []))
    sex = horse_sex(sex_age)
    if sex:
        names.update(surface_sires.get(sex, []))
    if sire_name not in names:
        return 0.0
    try:
        configured_bonus = float(data.get("bonus_points", 0.0))
    except (TypeError, ValueError):
        return 0.0
    return round(min(MUDDY_SIRE_MAX_BONUS, max(0.0, configured_bonus)), 3)


def normalize_bet_type(value: str) -> str:
    text = normalize_text(value).replace("３", "3")
    if "単勝" in text:
        return "単勝"
    if "ワイド" in text:
        return "ワイド"
    if "3連単" in text or "三連単" in text:
        return "3連単"
    if "3連複" in text or "三連複" in text:
        return "3連複"
    if "馬単" in text:
        return "馬単"
    if "馬連" in text or "馬複" in text:
        return "馬連"
    return text


def parse_result_rows(result_html: str, runners: list[PublicRunner]) -> list[PublicResultRow]:
    if not result_html:
        return []
    soup = BeautifulSoup(result_html, "html.parser")
    runner_names = {runner.number: runner.name for runner in runners}
    rows: list[PublicResultRow] = []
    seen: set[str] = set()
    for row in soup.find_all("tr"):
        cells = [normalize_text(cell.get_text(" ", strip=True)) for cell in row.find_all(["td", "th"])]
        cells = [cell for cell in cells if cell]
        if len(cells) < 3:
            continue
        rank = ""
        rank_index = -1
        for index, cell in enumerate(cells[:4]):
            match = re.fullmatch(r"([1-3])(?:着)?", cell)
            if match:
                rank = match.group(1)
                rank_index = index
                break
        if not rank or rank in seen:
            continue
        horse_number = ""
        for cell in cells[rank_index + 1 : rank_index + 5]:
            if re.fullmatch(r"\d{1,2}", cell):
                horse_number = cell
                break
        if not horse_number:
            continue
        horse_name = runner_names.get(horse_number, "")
        if not horse_name:
            number_index = cells.index(horse_number)
            for cell in cells[number_index + 1 : number_index + 5]:
                if not re.fullmatch(r"[\d:.,+-]+", cell) and "人気" not in cell:
                    horse_name = cell
                    break
        if not horse_name:
            continue
        rows.append(PublicResultRow(rank=rank, horse_number=horse_number, horse_name=horse_name))
        seen.add(rank)
        if len(rows) == 3:
            break
    return sorted(rows, key=lambda item: int(item.rank))


def parse_payouts(result_html: str) -> list[PublicPayout]:
    if not result_html:
        return []
    soup = BeautifulSoup(result_html, "html.parser")
    payouts: list[PublicPayout] = []
    seen: set[tuple[str, str, str]] = set()
    for item in soup.select(".refund_area li"):
        bet_type_node = item.find("dt")
        bet_type = normalize_bet_type(bet_type_node.get_text(" ", strip=True) if bet_type_node else "")
        if bet_type not in {"単勝", "ワイド", "馬連", "馬単", "3連複", "3連単"}:
            continue
        for line in item.select(".line"):
            number_node = line.select_one(".num")
            yen_node = line.select_one(".yen")
            combination = normalize_text(number_node.get_text(" ", strip=True) if number_node else "")
            amount = normalize_text(yen_node.get_text("", strip=True) if yen_node else "")
            if amount and not amount.endswith("円"):
                amount = f"{amount}円"
            if not combination or not amount:
                continue
            key = (bet_type, combination, amount)
            if key in seen:
                continue
            payouts.append(PublicPayout(bet_type=bet_type, combination=combination, amount=amount))
            seen.add(key)
    for row in soup.find_all("tr"):
        cells = [normalize_text(cell.get_text(" ", strip=True)) for cell in row.find_all(["td", "th"])]
        cells = [cell for cell in cells if cell]
        if len(cells) < 2:
            continue
        row_text = " ".join(cells)
        bet_type = normalize_bet_type(row_text)
        if bet_type not in {"単勝", "ワイド", "馬連", "馬単", "3連複", "3連単"}:
            continue
        amount = next((cell for cell in cells if re.search(r"\d[\d,]*\s*円", cell)), "")
        number_cells = [cell for cell in cells if re.search(r"\d{1,2}", cell)]
        combination = number_cells[0] if number_cells else ""
        if not amount or not combination:
            continue
        key = (bet_type, combination, amount)
        if key in seen:
            continue
        payouts.append(PublicPayout(bet_type=bet_type, combination=combination, amount=amount))
        seen.add(key)
    return payouts


def enrich_result(race: PublicRace, target_date: dt.date) -> None:
    if not should_fetch_result(target_date, race.start_time):
        race.result_status = "未確定"
        return
    try:
        result_html = fetch_result_html(race.result_url)
    except Exception:
        race.result_status = "結果取得失敗"
        return
    race.result_rows = parse_result_rows(result_html, race.runners)
    race.payouts = parse_payouts(result_html)
    race.result_status = "確定" if race.result_rows else "未確定"


def parse_finish_time(value: str) -> float | None:
    match = re.search(r"(?<!\d)(\d+):(\d{2}\.\d)(?!\d)", value)
    if match:
        return int(match.group(1)) * 60 + float(match.group(2))
    return None


def normalize_race_class_text(text: str) -> str:
    return unicodedata.normalize("NFKC", normalize_text(text)).upper()


def race_class_bonus(text: str) -> float:
    normalized = normalize_race_class_text(text)
    for _, pattern, bonus in CLASS_WEIGHT_BONUS_RULES:
        if re.search(pattern, normalized):
            return bonus
    return 0.0


def parse_finish_place(text: str) -> int | None:
    place_match = re.search(r"(\d+)\s*着", normalize_text(text))
    return int(place_match.group(1)) if place_match else None


def adjusted_race_class_score(text: str, grade_target: bool = False) -> float:
    normalized = normalize_race_class_text(text)
    if grade_target and any(re.search(pattern, normalized) for pattern in LOWER_CLASS_PATTERNS):
        return 0.0
    bonus = race_class_bonus(text)
    place = parse_finish_place(text)
    if place is not None and place >= 6:
        return bonus * 0.5
    return bonus


def normalize_surface(value: str) -> str:
    if value in {"芝", "ダート"}:
        return value
    if value == "ダ":
        return "ダート"
    return ""


def parse_past_course_values(text: str) -> tuple[int | None, str, float | None]:
    course_pattern = r"(?:(\d{3,4})(?:m)?\s*(芝ダ|芝|ダート|ダ)|(芝ダ|芝|ダート|ダ)\s*(\d{3,4})(?:m)?)"
    time_pattern = r"(\d+:\d{2}\.\d|\d{2}\.\d)"
    course_time_match = re.search(rf"{course_pattern}\s*{time_pattern}", text)
    course_match = course_time_match or re.search(course_pattern, text)
    if not course_match:
        return None, "", parse_finish_time(text)

    distance_text = course_match.group(1) or course_match.group(4)
    surface_text = course_match.group(2) or course_match.group(3) or ""
    seconds = parse_finish_time(course_time_match.group(5)) if course_time_match else parse_finish_time(text)
    if course_time_match and seconds is None:
        seconds = float(course_time_match.group(5))
    return int(distance_text) if distance_text else None, normalize_surface(surface_text), seconds


def adjusted_recent_weight(base_weight: float, text: str, place: int | None = None) -> float:
    return round(base_weight, 6)


def is_grade_race(race: PublicRace | None) -> bool:
    return race is not None and bool(re.search(GRADE_RACE_PATTERN, normalize_race_class_text(race.title)))


def best_recent_class_score(horse: InternalHorse, grade_target: bool = False) -> float:
    return max((adjusted_race_class_score(text, grade_target) for text in horse.past_texts), default=0.0)


def apply_class_rank_bonuses(horses: list[InternalHorse], race: PublicRace | None = None) -> None:
    grade_target = is_grade_race(race)
    scores = {horse.number: best_recent_class_score(horse, grade_target) for horse in horses}
    ranked_scores = sorted({score for score in scores.values() if score > 0.0}, reverse=True)
    bonus_by_rank = [6.0, 4.0, 2.0]
    bonus_by_score = {score: bonus_by_rank[index] for index, score in enumerate(ranked_scores[: len(bonus_by_rank)])}
    for horse in horses:
        horse.class_rank_bonus = bonus_by_score.get(scores[horse.number], 0.0)


def horse_number(horse: InternalHorse) -> int:
    return int(horse.number) if horse.number.isdigit() else 99


def is_venue_race(race: PublicRace, venue: str) -> bool:
    return venue in race.venue


def turn_direction_for_venue(value: str) -> str:
    text = normalize_text(value)
    if any(venue in text for venue in LEFT_TURN_VENUES):
        return "left"
    if any(venue in text for venue in RIGHT_TURN_VENUES):
        return "right"
    return ""


def parse_past_turn_direction_result(text: str) -> tuple[str, float, bool, bool] | None:
    """Return direction and normalized finish data for a known JRA past performance."""
    direction = turn_direction_for_venue(text)
    place = parse_finish_place(text)
    field_match = re.search(r"(\d+)\s*頭", normalize_text(text))
    if not direction or place is None or field_match is None:
        return None
    field_size = int(field_match.group(1))
    if field_size < 2 or place < 1 or place > field_size:
        return None
    finish_quality = (field_size + 1 - place) / field_size
    is_top_three = place <= 3
    is_poor = place / field_size >= 0.7
    return direction, finish_quality, is_top_three, is_poor


def weighted_average(values: list[tuple[float, float]]) -> float:
    if not values:
        return 0.0
    weight_total = sum(weight for weight, _value in values)
    if weight_total <= 0.0:
        return 0.0
    return sum(weight * value for weight, value in values) / weight_total


def turn_direction_bias(horse: InternalHorse, race: PublicRace) -> float:
    """Score proven left/right-turn preference only when both directions are comparable."""
    target_direction = turn_direction_for_venue(race.venue)
    if not target_direction:
        return 0.0

    target_runs: list[tuple[float, float, bool, bool]] = []
    opposite_runs: list[tuple[float, float, bool, bool]] = []
    for weight, text in zip(RECENT_WEIGHTS, horse.past_texts):
        parsed = parse_past_turn_direction_result(text)
        if parsed is None:
            continue
        direction, finish_quality, is_top_three, is_poor = parsed
        item = (weight, finish_quality, is_top_three, is_poor)
        if direction == target_direction:
            target_runs.append(item)
        else:
            opposite_runs.append(item)

    if len(target_runs) < TURN_DIRECTION_MIN_TARGET_STARTS or len(opposite_runs) < TURN_DIRECTION_MIN_OPPOSITE_STARTS:
        return 0.0

    target_form = weighted_average([(weight, quality) for weight, quality, _top_three, _poor in target_runs])
    opposite_form = weighted_average([(weight, quality) for weight, quality, _top_three, _poor in opposite_runs])
    form_edge = target_form - opposite_form
    target_top_three_rate = weighted_average([(weight, float(is_top_three)) for weight, _quality, is_top_three, _poor in target_runs])
    target_poor_rate = weighted_average([(weight, float(is_poor)) for weight, _quality, _top_three, is_poor in target_runs])

    if target_form >= 0.65 and form_edge >= 0.12 and target_top_three_rate >= 0.5:
        return round(
            min(
                TURN_DIRECTION_MAX_BONUS,
                (target_form - 0.5) * 3.0 + form_edge * 3.0 + target_top_three_rate,
            ),
            3,
        )
    if target_form <= 0.4 and form_edge <= -0.12 and target_poor_rate >= 0.5:
        return round(
            -min(
                TURN_DIRECTION_MAX_PENALTY,
                (0.5 - target_form) * 4.0 + (-form_edge) * 3.0 + target_poor_rate * 1.4,
            ),
            3,
        )
    return 0.0


def apply_turn_direction_bias(horses: list[InternalHorse], race: PublicRace) -> None:
    for horse in horses:
        horse.turn_direction_bias_score = turn_direction_bias(horse, race)


def frame_position(horse: InternalHorse, field_size: int) -> float:
    if horse.frame_number.isdigit():
        frame = int(horse.frame_number)
        if 1 <= frame <= 8:
            return (frame - 1) / 7
    number = horse_number(horse)
    return (number - 1) / max(field_size - 1, 1)


def latest_past_distance(horse: InternalHorse) -> int | None:
    for text in horse.past_texts:
        distance, _surface, _seconds = parse_past_course_values(text)
        if distance is not None:
            return distance
    return None


def has_many_hanshin_turf_1400_extenders(horses: list[InternalHorse]) -> bool:
    distances = [latest_past_distance(horse) for horse in horses]
    known = [distance for distance in distances if distance is not None]
    if not known:
        return False
    return sum(distance <= 1200 for distance in known) / len(known) >= 1 / 3


def is_distance_shortener(horse: InternalHorse, race_distance: int) -> bool:
    previous_distance = latest_past_distance(horse)
    return previous_distance is not None and previous_distance > race_distance


def course_layout(race: PublicRace) -> str:
    """Return an explicitly published turf layout, when the source supplies one."""
    text = normalize_text(f"{race.title} {race.course}")
    if "Aコース" in text:
        return "A"
    if "Bコース" in text:
        return "B"
    return ""


def hanshin_course_bias(horse: InternalHorse, race: PublicRace, field_size: int, many_1400_extenders: bool) -> float:
    """Return the distance-specific, pre-race course adjustment for Hanshin."""
    if not is_venue_race(race, "阪神"):
        return 0.0

    surface, distance = parse_course_condition(race.course)
    if distance is None:
        return 0.0

    draw = frame_position(horse, field_size)
    inside = 1.0 - 2.0 * draw
    outside = -inside
    if surface == "ダート":
        bias = outside * 3.0
        if distance in {1400, 2000}:
            bias += outside * 2.0
        return round(bias, 3)

    if surface != "芝":
        return 0.0
    if distance == 1200:
        return round(inside * 3.0, 3)
    if distance == 1400:
        previous_distance = latest_past_distance(horse)
        return 2.0 if many_1400_extenders and previous_distance is not None and previous_distance >= 1600 else 0.0
    if distance in {1600, 1800}:
        return round(inside * 1.5, 3)
    if distance == 2000:
        return round(inside * 3.0, 3)
    if distance == 2400:
        return round(inside * 2.0, 3)
    return 0.0


def kyoto_course_bias(horse: InternalHorse, race: PublicRace, field_size: int) -> float:
    """Return the distance-specific, pre-race course adjustment for Kyoto."""
    if not is_venue_race(race, "京都"):
        return 0.0

    surface, distance = parse_course_condition(race.course)
    if distance is None:
        return 0.0

    draw = frame_position(horse, field_size)
    inside = 1.0 - 2.0 * draw
    outside = -inside
    shortener = 1.0 if is_distance_shortener(horse, distance) else 0.0

    if surface == "芝":
        if distance == 1200:
            return round(inside * 3.0, 3)
        if distance == 1400:
            return round(shortener * 1.0, 3)
        if distance in {1600, 1800}:
            return round(shortener * 1.2, 3)
        if distance == 2000:
            if "秋華賞" in race.title:
                return 0.0
            return round(inside * 2.5, 3)
        if distance == 2200:
            return round(shortener * 1.4, 3)
        if distance >= 3000:
            return round(inside * 1.2, 3)
        return 0.0

    if surface == "ダート":
        if distance == 1400:
            return round(outside * 2.0 + shortener * 1.0, 3)
        if distance == 1800:
            return round(inside * 2.0, 3)
        if distance == 1900:
            return round(inside * 2.0, 3)
    return 0.0


def fukushima_course_bias(horse: InternalHorse, race: PublicRace, field_size: int) -> float:
    """Return the pre-race course adjustment supported by Fukushima's published layout."""
    if not is_venue_race(race, "福島"):
        return 0.0

    surface, distance = parse_course_condition(race.course)
    if distance is None:
        return 0.0

    draw = frame_position(horse, field_size)
    inside = 1.0 - 2.0 * draw
    outside = -inside
    shortener = 1.0 if is_distance_shortener(horse, distance) else 0.0

    if surface == "芝":
        if distance in {1200, 1800}:
            layout = course_layout(race)
            if layout == "A":
                return round(inside * 2.0, 3)
            if layout == "B":
                return round(outside * 2.0, 3)
            return 0.0
        if distance == 2000:
            sire_bonus = 1.5 if horse.sire_name == "キズナ" else 0.0
            return round(sire_bonus, 3)
        if distance == 2600:
            sire_bonus = 2.0 if horse.sire_name in {"オルフェーヴル", "ゴールドシップ"} else 0.0
            return round(sire_bonus, 3)
        return 0.0

    if surface == "ダート" and distance == 1700:
        return round(shortener * 1.0, 3)
    return 0.0


def course_bias(horse: InternalHorse, race: PublicRace, field_size: int, many_1400_extenders: bool) -> float:
    return round(
        hanshin_course_bias(horse, race, field_size, many_1400_extenders)
        + kyoto_course_bias(horse, race, field_size)
        + fukushima_course_bias(horse, race, field_size),
        3,
    )


def apply_course_bias(horses: list[InternalHorse], race: PublicRace) -> None:
    many_1400_extenders = has_many_hanshin_turf_1400_extenders(horses)
    field_size = len(horses)
    for horse in horses:
        horse.course_bias_score = course_bias(horse, race, field_size, many_1400_extenders)


def parse_horses(detail_html: str) -> list[InternalHorse]:
    soup = BeautifulSoup(detail_html, "html.parser")
    table = soup.find("table", class_="basic") or soup.find("table")
    if table is None:
        return []
    horses: list[InternalHorse] = []
    for row in table.find_all("tr"):
        cells = row.find_all(["td", "th"], recursive=False)
        if len(cells) < 8:
            continue
        number = normalize_text(cells[1].get_text(" ", strip=True))
        if not number.isdigit():
            continue
        frame_match = re.search(r"\d+", normalize_text(cells[0].get_text(" ", strip=True)))
        horse_cell = cells[2]
        name_node = horse_cell.select_one(".name a") or horse_cell.select_one("a")
        name = normalize_text(name_node.get_text(" ", strip=True) if name_node else "")
        if not name:
            continue
        horse_text = normalize_text(horse_cell.get_text(" ", strip=True))
        popularity_match = re.search(r"\((\d+)\s*番人気\s*\)", horse_text)
        sire_match = re.search(r"父：\s*(.*?)\s+母：", horse_text)
        dam_sire_match = re.search(r"(?:母の父|母父)：\s*(.*?)(?:\s+(?:母の母|馬主|生産者|産地|調教師)：|$)", horse_text)
        win_node = horse_cell.select_one(".cell.win")
        prize_text = win_node.get("title") if win_node and win_node.get("title") else (win_node.get_text(" ", strip=True) if win_node else "")
        result_node = horse_cell.select_one(".cell.result")
        jockey_text = normalize_text(cells[3].get_text(" ", strip=True))
        sex_age = jockey_text.split("kg", 1)[0].strip() if "kg" in jockey_text else jockey_text
        jockey = jockey_text.split("kg", 1)[1].strip() if "kg" in jockey_text else ""
        horses.append(
            InternalHorse(
                number=number,
                name=name,
                frame_number=frame_match.group(0) if frame_match else "",
                popularity_rank=int(popularity_match.group(1)) if popularity_match else None,
                sex_age=sex_age,
                jockey=jockey,
                record=normalize_text(result_node.get_text(" ", strip=True) if result_node else ""),
                prize_yen=yen_value(prize_text),
                sire_name=sire_match.group(1).strip() if sire_match else "",
                dam_sire_name=dam_sire_match.group(1).strip() if dam_sire_match else "",
                past_texts=[normalize_text(cell.get_text(" ", strip=True)) for cell in cells[4:8]],
            )
        )
    return horses


def score_horse(horse: InternalHorse) -> float:
    score = 0.0
    for base_weight, text in zip(RECENT_WEIGHTS, horse.past_texts):
        place_match = re.search(r"(\d+)\s*着", text)
        field_match = re.search(r"(\d+)\s*頭", text)
        pop_match = re.search(r"(\d+)\s*番人気", text)
        diff_match = re.search(r"\(([-+]?\d+(?:\.\d+)?)\)", text)
        place = int(place_match.group(1)) if place_match else None
        weight = adjusted_recent_weight(base_weight, text, place)
        if place_match and field_match:
            field = max(int(field_match.group(1)), 1)
            score += max(0.0, (field + 1 - place) / field) * 8.0 * weight
            if place <= 3:
                score += (4 - place) * 1.4 * weight
        if pop_match:
            pop = int(pop_match.group(1))
            score += max(0.0, 18 - pop) * 0.12 * weight
        if diff_match:
            margin = float(diff_match.group(1))
            if margin >= 0:
                score += max(0.0, 2.0 - margin) * 0.75 * weight
    score += (19 - int(horse.number)) * 0.015
    return round(score, 3)


def public_pick(mark: str, horse: InternalHorse, popularity_status: str, note: str) -> PublicPick:
    return PublicPick(
        mark=mark,
        name=horse.name,
        popularity_rank=horse.popularity_rank,
        popularity_status=popularity_status,
        score=horse.score,
        note=note,
        horse_number=horse.number,
        sire_name=horse.sire_name,
        dam_sire_name=horse.dam_sire_name,
    )


@lru_cache(maxsize=8)
def load_time_pars(path: Path) -> tuple[dt.date | None, dict[tuple[str, str, int, str], float]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        through = dt.date.fromisoformat(data["last_race_date"])
        pars = {}
        for record in data["records"]:
            seconds = float(record["par_seconds"])
            distance = int(record["distance_m"])
            if int(record["race_count"]) >= MIN_TIME_PAR_RACES and math.isfinite(seconds) and seconds > 0 and distance > 0:
                pars[(record["venue"], record["surface"], distance, record["going_group"])] = seconds
        return through, pars
    except FileNotFoundError:
        return None, {}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Time par table unavailable: {path.name}: {exc}", flush=True)
        return None, {}


def time_signal(horse: InternalHorse, surface: str, distance: int, target_date: dt.date,
                pars: dict[tuple[str, str, int, str], float]) -> float | None:
    total = weight_total = 0.0
    recent = []
    for raw in horse.past_texts:
        text = unicodedata.normalize("NFKC", raw).strip()
        header = TIME_PAST_HEADER.match(text)
        if not header or not parse_finish_place(text) or "障害" in text:
            continue
        try:
            past_date = dt.date(*(int(header[i]) for i in (1, 2, 3)))
        except ValueError:
            continue
        if not dt.date(target_date.year, 1, 1) <= past_date < target_date:
            continue
        recent.append((header[4], TIME_PAST_CLOCK.search(text)))
    for weight, (venue, clock) in zip(RECENT_WEIGHTS, recent):
        if not clock:
            continue
        past_distance = int((clock[1] or clock[4]).replace(",", ""))
        gap = abs(past_distance - distance)
        if TIME_SURFACES[clock[2] or clock[3]] != surface or gap > min(400, distance * 0.25):
            continue
        par = pars.get((venue, surface, past_distance, TIME_GOING_GROUPS[clock[7]]))
        seconds = int(clock[5] or 0) * 60 + float(clock[6])
        if par and past_distance / 26 <= seconds <= past_distance / 7:
            total += weight * (1 - gap / distance) * (par - seconds) / par
            weight_total += weight
    return total / weight_total if weight_total else None


def percentile_scores(values: dict[str, float]) -> dict[str, float]:
    groups: dict[float, list[str]] = {}
    for number, score in values.items():
        groups.setdefault(score, []).append(number)
    output = {}
    offset = 0
    for score, numbers in sorted(groups.items()):
        percentile = 100 * (offset + (len(numbers) - 1) / 2) / (len(values) - 1) if len(values) > 1 else 50.0
        output.update(dict.fromkeys(numbers, percentile))
        offset += len(numbers)
    return output


def apply_time_blend(horses: list[InternalHorse], race: PublicRace, target_date: dt.date) -> bool:
    surface, distance = parse_course_condition(race.course)
    if surface not in TIME_SURFACES or not distance or "障害" in race.title:
        return False
    through, pars = load_time_pars(TIME_PAR_DIR / f"jra_time_pars_{target_date.year}.json")
    if not through or through >= target_date or not pars:
        return False
    values = {}
    for horse in horses:
        value = time_signal(horse, TIME_SURFACES[surface], distance, target_date, pars)
        if value is not None:
            values[horse.number] = value
    if len(values) < 2:
        return False
    base = percentile_scores({horse.number: horse.score for horse in horses})
    times = percentile_scores(values)
    for horse in horses:
        horse.score = round((1 - TIME_WEIGHT) * base[horse.number] + TIME_WEIGHT * times.get(horse.number, 50.0), 9)
    return True


def make_picks(
    horses: list[InternalHorse],
    popularity_status: str = "中間",
    race: PublicRace | None = None,
    target_date: dt.date | None = None,
) -> list[PublicPick]:
    for horse in horses:
        horse.score = score_horse(horse)
        if race is not None:
            horse.sire_fit_score = sire_fit_score(horse.sire_name, race.course, horse.dam_sire_name)
            horse.muddy_sire_bonus = muddy_sire_bonus(horse.sire_name, horse.sex_age, race)
    apply_class_rank_bonuses(horses, race)
    if race is not None:
        apply_course_bias(horses, race)
        apply_turn_direction_bias(horses, race)
    for horse in horses:
        if race is not None:
            horse.score = round(
                horse.score
                + horse.sire_fit_score * 0.08
                + horse.class_rank_bonus
                + horse.course_bias_score
                + horse.turn_direction_bias_score
                + horse.muddy_sire_bonus,
                3,
            )
    base_scores = {horse.number: horse.score for horse in horses}
    time_blended = race is not None and target_date is not None and apply_time_blend(horses, race, target_date)
    # Stable sorting also leaves the full runner list in the same order as the marks on ties.
    if time_blended:
        horses.sort(key=lambda item: (-item.score, -base_scores[item.number], horse_number(item), item.name))
    ranked = horses[:5] if time_blended else sorted(horses, key=lambda item: (-item.score, horse_number(item), item.name))[:5]
    picks: list[PublicPick] = []
    for mark, horse in zip(MARKS, ranked):
        note = TIME_BLEND_NOTE if time_blended else ("近走・実績+血統適性指数" if race is not None else "近走・実績指数")
        picks.append(public_pick(mark, horse, popularity_status, note))
    return picks


def fetch_official_races(target_date: dt.date, delay_seconds: float = 1.2) -> list[PublicRace]:
    meetings = fetch_meetings(target_date)
    races: list[PublicRace] = []
    for venue, meeting_cname in meetings:
        time.sleep(delay_seconds)
        venue_races = parse_race_list(venue, meeting_cname)
        for race in venue_races:
            race.odds_status = odds_status_for_race(target_date, race.start_time)
            time.sleep(delay_seconds)
            horses = fetch_horses_with_retry(race)
            race.picks = make_picks(horses, race.odds_status, race, target_date)
            race.runners = [
                PublicRunner(
                    number=horse.number,
                    name=horse.name,
                    popularity_rank=horse.popularity_rank,
                    sire_name=horse.sire_name,
                    dam_sire_name=horse.dam_sire_name,
                    score=horse.score,
                )
                for horse in horses
            ]
            enrich_result(race, target_date)
        races.extend(venue_races)
    return races


def fetch_next_available_races(start_date: dt.date, delay_seconds: float = 1.2, days: int = 4) -> tuple[dt.date, list[PublicRace]]:
    last_races: list[PublicRace] = []
    for offset in range(days):
        candidate = start_date + dt.timedelta(days=offset)
        races = fetch_official_races(candidate, delay_seconds)
        if races:
            return candidate, races
        last_races = races
    return start_date, last_races


def freeze_started_predictions(
    races: list[PublicRace],
    previous_races: list[PublicRace],
    target_date: dt.date,
    now: dt.datetime | None = None,
) -> None:
    current = now or dt.datetime.now(JST)
    previous_by_key = {(race.venue, race.race_no): race for race in previous_races}
    for race in races:
        start_at = parse_start_datetime(target_date, race.start_time)
        previous = previous_by_key.get((race.venue, race.race_no))
        if start_at is not None and current >= start_at and previous is not None and previous.picks:
            race.picks = previous.picks
            race.saved_plan = previous.saved_plan
            previous_scores = {runner.number: runner.score for runner in previous.runners}
            for runner in race.runners:
                if runner.number in previous_scores:
                    runner.score = previous_scores[runner.number]


def pick_lookup(picks: list[PublicPick]) -> dict[str, PublicPick]:
    return {pick.mark: pick for pick in picks}


def format_formula(marks: list[str], lookup: dict[str, PublicPick]) -> str:
    return " / ".join(f"{mark} {lookup[mark].name}" for mark in marks if mark in lookup)


def bet_definitions(target_date: dt.date | None = None) -> list[dict[str, object]]:
    if target_date is None or target_date >= BET_RULES_V4_START:
        if target_date is None or target_date >= EXACTA_START:
            tickets = [("◎", mark) for mark in MARKS[1:]]
            first_bet = {"label": "馬単", "formula": "◎ → ○▲△☆", "count": len(tickets), "tickets": tickets}
        else:
            tickets = list(combinations(("○", "▲", "△"), 2))
            first_bet = {"label": "ワイドBOX", "formula": "○▲△ BOX", "count": len(tickets), "tickets": tickets}
        trio = list(combinations(MARKS, 3))
        trifecta = [
            combo
            for combo in product(["◎", "○"], ["◎", "○", "▲"], MARKS)
            if len(set(combo)) == 3
        ]
        return [
            first_bet,
            {"label": "3連複BOX", "formula": "◎○▲△☆ BOX", "count": len(trio), "tickets": trio},
            {"label": "3連単フォーメーション", "formula": "◎○ - ◎○▲ - ◎○▲△☆", "count": len(trifecta), "tickets": trifecta},
        ]
    if target_date is None or target_date >= BET_RULES_V3_START:
        umaren = [("◎", mark) for mark in ("○", "▲", "△", "☆")]
        trio = list(combinations(MARKS, 3))
        trifecta = [
            combo
            for combo in product(["◎", "○"], ["◎", "○", "▲"], MARKS)
            if len(set(combo)) == 3
        ]
        return [
            {"label": "馬連フォーメーション", "formula": "◎ - ○▲△☆", "count": len(umaren), "tickets": umaren},
            {"label": "3連複BOX", "formula": "◎○▲△☆ BOX", "count": len(trio), "tickets": trio},
            {"label": "3連単フォーメーション", "formula": "◎○ - ◎○▲ - ◎○▲△☆", "count": len(trifecta), "tickets": trifecta},
        ]

    if target_date is not None and target_date < STANDARD_MARK_RULES_V2_START:
        umaren = []
        for left in ["◎", "○"]:
            for right in ["○", "▲", "△", "☆"]:
                if left != right:
                    pair = tuple(sorted((left, right), key=MARKS.index))
                    if pair not in umaren:
                        umaren.append(pair)
        trio = []
        for combo in product(["◎", "○"], ["◎", "○", "▲"], ["▲", "△", "☆"]):
            if len(set(combo)) != 3:
                continue
            ticket = tuple(sorted(combo, key=MARKS.index))
            if ticket not in trio:
                trio.append(ticket)
        trifecta = [
            combo
            for combo in product(["◎", "○"], ["◎", "○", "▲"], MARKS)
            if len(set(combo)) == 3
        ]
        return [
            {"label": "馬連フォーメーション", "formula": "◎○ - ○▲△☆", "count": len(umaren), "tickets": umaren},
            {"label": "3連複フォーメーション", "formula": "◎○ - ◎○▲ - ▲△☆", "count": len(trio), "tickets": trio},
            {"label": "3連単フォーメーション", "formula": "◎○ - ◎○▲ - ◎○▲△☆", "count": len(trifecta), "tickets": trifecta},
        ]

    win = [("◎",)]
    trio = list(combinations(MARKS, 3))
    trifecta = [
        combo
        for combo in product(["◎", "○"], ["◎", "○", "▲"], MARKS)
        if len(set(combo)) == 3
    ]
    return [
        {"label": "単勝", "formula": "◎", "count": len(win), "tickets": win},
        {"label": "3連複BOX", "formula": "◎○▲△☆ BOX", "count": len(trio), "tickets": trio},
        {"label": "3連単フォーメーション", "formula": "◎○ - ◎○▲ - ◎○▲△☆", "count": len(trifecta), "tickets": trifecta},
    ]


def choose_plan(picks: list[PublicPick], *, revision: int = 2) -> tuple[str, list[dict]]:
    lookup = pick_lookup(picks)
    if not all(mark in lookup for mark in MARKS):
        return "印が未確定", []
    selected = [lookup[m] for m in MARKS]
    if len({p.horse_number for p in selected if p.horse_number}) != 5:
        return "馬番が未確定", []
    top, second, third = selected[:3]
    rank = top.popularity_rank
    gap = top.score - second.score
    if not rank or not second.popularity_rank:
        return "人気未取得", []
    if rank == 1 and (gap >= 8 or second.popularity_rank == 2):
        return "上位人気に集中・低配当警戒", []
    if top.score - third.score < 2:
        return "上位3頭が拮抗", []

    def section(label, formula, tickets):
        rows = list(tickets)
        return dict(label=label, formula=formula, tickets=rows, count=len(rows))

    pairs = [("◎", mark) for mark in MARKS[1:]]
    quinella = section("馬連", "◎ − ○▲△☆", pairs)
    wide = section("ワイド", "◎ − ○▲△☆", pairs)
    pair = section("馬連", "◎ − ○", pairs[:1])
    if revision == 1:
        exacta, trio, trifecta = bet_definitions(EXACTA_START)
    if gap >= 8 and 3 <= rank <= 5 and second.score - third.score >= 3:
        if revision == 1:
            return "上位2頭優勢・◎は3〜5番人気", [exacta, trifecta]
        return "上位2頭優勢・◎の複勝圏を重視", [wide, pair]
    if gap >= 5 and rank <= 5:
        if revision == 1:
            return "◎優勢・相手を広く", [exacta, quinella]
        return "◎優勢・着順を問わず流す", [quinella]
    if rank >= 6:
        return "人気薄の◎・複勝圏狙い", [wide]
    if gap < 2:
        if revision == 1:
            return "二強・着順不問", [trio]
        return "二強・◎○に絞る", [section("ワイド", "◎ − ○", pairs[:1]), pair]
    axis = section("3連複", "◎軸 − ○▲△☆", (("◎", a, b) for a, b in combinations(MARKS[1:], 2)))
    return "◎を軸に相手分散", [quinella, axis]


def race_plan(race: PublicRace, day: dt.date | None) -> tuple[str, list[dict]]:
    if day and day >= PLAN_START:
        return race.saved_plan or choose_plan(race.picks)
    return "", bet_sections(race.picks, day)


def bet_sections(picks: list[PublicPick], target_date: dt.date | None = None) -> list[dict[str, object]]:
    if target_date and target_date >= PLAN_START:
        return choose_plan(picks)[1]
    lookup = pick_lookup(picks)
    if len(lookup) < 5:
        return []
    return bet_definitions(target_date)


def normalize_numbers(value: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\d{1,2}", value))


def payout_for_type(payouts: list[PublicPayout], bet_type: str) -> PublicPayout | None:
    normalized = normalize_bet_type(bet_type)
    for payout in payouts:
        if normalize_bet_type(payout.bet_type) == normalized:
            return payout
    return None


def payouts_for_ticket(payouts: list[PublicPayout], bet_type: str, numbers: tuple[str, ...]) -> list[PublicPayout]:
    expected = set(numbers)
    normalized = normalize_bet_type(bet_type)
    return [
        payout
        for payout in payouts
        if normalize_bet_type(payout.bet_type) == normalized
        and (normalize_numbers(payout.combination) == numbers if normalized in {"馬単", "3連単"}
             else set(normalize_numbers(payout.combination)) == expected)
    ]


def winning_marks(race: PublicRace) -> tuple[str | None, ...]:
    number_to_mark = {pick.horse_number: pick.mark for pick in race.picks if pick.horse_number and pick.mark}
    return tuple(
        number_to_mark.get(row.horse_number)
        for row in sorted(race.result_rows, key=lambda item: int(item.rank) if item.rank.isdigit() else 99)
    )


def section_payout_type(label: str) -> str:
    if "単勝" in label:
        return "単勝"
    if "ワイド" in label:
        return "ワイド"
    if "3連単" in label:
        return "3連単"
    if "3連複" in label:
        return "3連複"
    if "馬単" in label:
        return "馬単"
    if "馬連" in label:
        return "馬連"
    return ""


def is_winning_ticket(label: str, ticket: tuple[str, ...], marks: tuple[str | None, ...]) -> bool:
    if "単勝" in label:
        return len(marks) >= 1 and marks[0] is not None and tuple(ticket) == (marks[0],)
    if "ワイド" in label:
        return len(marks) >= 3 and set(ticket).issubset({mark for mark in marks[:3] if mark is not None})
    if "馬連" in label:
        return len(marks) >= 2 and None not in marks[:2] and set(ticket) == set(marks[:2])
    if "3連複" in label:
        return len(marks) >= 3 and None not in marks[:3] and set(ticket) == set(marks[:3])
    if "3連単" in label:
        return len(marks) >= 3 and None not in marks[:3] and tuple(ticket) == tuple(marks[:3])
    if "馬単" in label:
        return len(marks) >= 2 and None not in marks[:2] and tuple(ticket) == tuple(marks[:2])
    return False


def bet_outcomes(race: PublicRace, target_date: dt.date | None = None) -> list[dict[str, object]]:
    sections = race_plan(race, target_date)[1]
    if not sections:
        return []
    if not race.result_rows:
        return [
            {
                "label": section["label"],
                "formula": section["formula"],
                "count": section["count"],
                "status": "pending",
                "amount": "",
            }
            for section in sections
        ]
    marks = winning_marks(race)
    outcomes = []
    for section in sections:
        label = str(section["label"])
        hit_tickets = [
            tuple(ticket)
            for ticket in section["tickets"]
            if is_winning_ticket(label, tuple(ticket), marks)
        ]
        hit = bool(hit_tickets)
        payout_type = section_payout_type(label)
        payout = payout_for_type(race.payouts, payout_type)
        payout_details: list[dict[str, str]] = []
        if target_date and target_date >= PLAN_START:
            lookup = pick_lookup(race.picks)
            for ticket in section["tickets"]:
                numbers = tuple(lookup[m].horse_number for m in ticket)
                matches = payouts_for_ticket(race.payouts, payout_type, numbers)
                if matches:
                    sep = "→" if payout_type in {"馬単", "3連単"} else "-"
                    payout_details.append({"ticket": sep.join(ticket), "amount": matches[0].amount})
            hit = bool(payout_details)
            if not hit and (not payout or hit_tickets):
                outcomes.append(dict(label=label, formula=section["formula"], count=section["count"],
                                     status="pending", amount=""))
                continue
        elif payout_type == "馬単":
            lookup = pick_lookup(race.picks)
            first = {row.horse_number for row in race.result_rows if row.rank == "1"}
            second = first if len(first) > 1 else {row.horse_number for row in race.result_rows if row.rank == "2"}
            winning_pairs = {(a, b) for a in first for b in second if a != b}
            matched = []
            payout = None
            for ticket in section["tickets"]:
                numbers = tuple(lookup[mark].horse_number for mark in ticket)
                if numbers not in winning_pairs:
                    continue
                matches = payouts_for_ticket(race.payouts, payout_type, numbers)
                payout = matches[0] if matches else None
                matched.append({"ticket": "→".join(ticket), "amount": payout.amount if payout else ""})
            hit = bool(matched)
            if len(matched) > 1:
                payout_details = matched
        elif "ワイド" in label:
            lookup = pick_lookup(race.picks)
            for ticket in hit_tickets:
                numbers = tuple(lookup[mark].horse_number for mark in ticket if mark in lookup)
                matching_payouts = payouts_for_ticket(race.payouts, payout_type, numbers)
                payout_details.append(
                    {
                        "ticket": "-".join(ticket),
                        "amount": matching_payouts[0].amount if matching_payouts else "",
                    }
                )
        outcomes.append(
            {
                "label": label,
                "formula": section["formula"],
                "count": section["count"],
                "status": "hit" if hit else "miss",
                "amount": payout.amount if hit and payout and not payout_details else "",
                "payout_details": payout_details,
            }
        )
    return outcomes


def public_payload(date: dt.date, generated_at: str, races: list[PublicRace]) -> dict[str, object]:
    return {
        "date": date.isoformat(),
        "generated_at": generated_at,
        "source": "JRA official race card HTML",
        "races": [
            {
                "venue": race.venue,
                "race_no": race.race_no,
                "start_time": race.start_time,
                "title": race.title,
                "course": race.course,
                "going": race.going,
                "odds_status": race.odds_status,
                "result_status": race.result_status,
                "result_rows": [
                    {
                        "rank": row.rank,
                        "horse_number": row.horse_number,
                        "horse_name": row.horse_name,
                    }
                    for row in race.result_rows
                ],
                "payouts": [
                    {
                        "bet_type": payout.bet_type,
                        "combination": payout.combination,
                        "amount": payout.amount,
                    }
                    for payout in race.payouts
                ],
                "runners": [
                    {
                        "number": runner.number,
                        "name": runner.name,
                        "popularity_rank": runner.popularity_rank,
                        "score": runner.score,
                        "sire_name": runner.sire_name,
                        "dam_sire_name": runner.dam_sire_name,
                    }
                    for runner in race.runners
                ],
                "picks": [
                    {
                        "mark": pick.mark,
                        "name": pick.name,
                        "horse_number": pick.horse_number,
                        "score": pick.score,
                        "popularity_rank": pick.popularity_rank,
                        "popularity_status": pick.popularity_status,
                    }
                    for pick in race.picks
                ],
                "bets": race_plan(race, date)[1],
                **({"plan_reason": race_plan(race, date)[0]} if date >= PLAN_START else {}),
                "bet_outcomes": bet_outcomes(race, date),
            }
            for race in races
        ],
    }


def oci_payload(date: dt.date, generated_at: str, races: list[PublicRace]) -> dict[str, object]:
    payload = public_payload(date, generated_at, races)
    private_races = []
    for race in races:
        private_races.append(
            {
                "venue": race.venue,
                "race_no": race.race_no,
                "start_time": race.start_time,
                "title": race.title,
                "course": race.course,
                "going": race.going,
                "odds_status": race.odds_status,
                "result_url": race.result_url,
                "result_status": race.result_status,
                "result_rows": [
                    {
                        "rank": row.rank,
                        "horse_number": row.horse_number,
                        "horse_name": row.horse_name,
                    }
                    for row in race.result_rows
                ],
                "payouts": [
                    {
                        "bet_type": payout.bet_type,
                        "combination": payout.combination,
                        "amount": payout.amount,
                    }
                    for payout in race.payouts
                ],
                "runners": [
                    {
                        "number": runner.number,
                        "name": runner.name,
                        "popularity_rank": runner.popularity_rank,
                        "score": runner.score,
                        "sire_name": runner.sire_name,
                        "dam_sire_name": runner.dam_sire_name,
                    }
                    for runner in race.runners
                ],
                "picks": [
                    {
                        "mark": pick.mark,
                        "name": pick.name,
                        "horse_number": pick.horse_number,
                        "score": pick.score,
                        "popularity_rank": pick.popularity_rank,
                        "popularity_status": pick.popularity_status,
                        "sire_name": pick.sire_name,
                        "dam_sire_name": pick.dam_sire_name,
                    }
                    for pick in race.picks
                ],
                "bets": race_plan(race, date)[1],
                **({"plan_reason": race_plan(race, date)[0]} if date >= PLAN_START else {}),
                "bet_outcomes": bet_outcomes(race, date),
            }
        )
    payload["races"] = private_races
    payload["visibility"] = "oci-private"
    return payload


def load_public_payload(input_path: Path | None, target_date: dt.date) -> tuple[list[PublicRace], str]:
    if input_path is None:
        return [], ""
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    races: list[PublicRace] = []
    for item in payload.get("races", []):
        odds_status = str(item.get("odds_status", "中間"))
        picks = [
            PublicPick(
                mark=str(pick.get("mark", "")),
                name=str(pick.get("name", "")),
                popularity_rank=int(pick["popularity_rank"]) if pick.get("popularity_rank") else None,
                popularity_status=str(pick.get("popularity_status", odds_status)),
                score=float(pick.get("score") or 0.0),
                note="",
                horse_number=str(pick.get("horse_number", "")),
            )
            for pick in item.get("picks", [])
        ]
        result_rows = [
            PublicResultRow(
                rank=str(row.get("rank", "")),
                horse_number=str(row.get("horse_number", "")),
                horse_name=str(row.get("horse_name", "")),
            )
            for row in item.get("result_rows", [])
        ]
        payouts = [
            PublicPayout(
                bet_type=str(payout.get("bet_type", "")),
                combination=str(payout.get("combination", "")),
                amount=str(payout.get("amount", "")),
            )
            for payout in item.get("payouts", [])
        ]
        runners = [
            PublicRunner(
                number=str(runner.get("number", "")),
                name=str(runner.get("name", "")),
                popularity_rank=int(runner["popularity_rank"]) if runner.get("popularity_rank") else None,
                sire_name=str(runner.get("sire_name", "")),
                dam_sire_name=str(runner.get("dam_sire_name", "")),
                score=float(runner.get("score") or 0.0),
            )
            for runner in item.get("runners", [])
        ]
        races.append(
            PublicRace(
                venue=str(item.get("venue", "")),
                race_no=int(item.get("race_no", 0)),
                start_time=str(item.get("start_time", "")),
                title=str(item.get("title", "")),
                course=str(item.get("course", "")),
                official_url=str(item.get("official_url", "")),
                going=str(item.get("going", "")),
                result_url=str(item.get("result_url", "")),
                odds_status=odds_status,
                picks=picks,
                runners=runners,
                result_status=str(item.get("result_status", "未確定")),
                result_rows=result_rows,
                payouts=payouts,
                saved_plan=(item["plan_reason"], item["bets"]) if "plan_reason" in item else None,
            )
        )
    return races, str(payload.get("generated_at", ""))


def favicon_svg() -> str:
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#004b2b"/>
  <path d="M16 44c8-15 19-24 34-29" fill="none" stroke="#c8a342" stroke-width="7" stroke-linecap="round"/>
  <path d="M14 33c13 2 25-2 37-12" fill="none" stroke="#ffffff" stroke-width="5" stroke-linecap="round"/>
  <circle cx="20" cy="43" r="5" fill="#16a05d"/>
</svg>
"""


def render_picks(race: PublicRace) -> str:
    if not race.picks:
        return '<div class="picks muted">予想は準備中です。</div>'
    items = []
    for pick in race.picks:
        popularity = ""
        if pick.popularity_rank:
            popularity = f'<span class="popularity">{pick.popularity_rank} 人気（{html.escape(pick.popularity_status)}）</span>'
        score = f'<span class="pick-score" title="総合力指数">{pick.score:04.1f}</span>'
        horse_no = (
            f'<span class="pick-horse-no">{html.escape(pick.horse_number)}</span>'
            if pick.horse_number
            else '<span class="pick-horse-no is-empty" aria-hidden="true"></span>'
        )
        items.append(
            f"""
            <li>
              <span class="mark">{html.escape(pick.mark)}</span>
              {horse_no}
              <span class="pick-line"><b>{html.escape(pick.name)}</b>{score}{popularity}</span>
            </li>
            """
        )
    return f'<ol class="picks">{"".join(items)}</ol>'


def render_result_button(date_key: str, race: PublicRace) -> str:
    result_link = (
        f'<a class="source-link result-link" href="/result{html.escape(date_key)}.html#{html.escape(race_anchor_id(race))}">レース結果</a>'
        if race.result_rows
        else '<span class="source-link result-link disabled" aria-disabled="true">レース結果</span>'
    )
    return (
        f'<div class="race-actions">'
        f'{result_link}'
        f'<a class="source-link score-link" href="/scores{html.escape(date_key)}.html#{html.escape(race_anchor_id(race))}">全頭指数</a>'
        f"</div>"
    )


def render_common_bets(target_date: dt.date) -> str:
    if target_date >= PLAN_START:
        return '<div class="common-bets">各点100円　基本1,200円以内 ／ 上限3,000円　見＝購入なし　指数・人気による試算（オッズ未反映）</div>'
    rows = [
        (str(section["label"]), str(section["formula"]), f'{int(section["count"])}点')
        for section in bet_definitions(target_date)
    ]
    items = "".join(
        f'<li><strong>{html.escape(label)}</strong><span>{html.escape(formula)}</span><em>{html.escape(count)}</em></li>'
        for label, formula, count in rows
    )
    return f'<section class="common-bets" aria-label="各レース共通の買い目"><b>各レース共通の買い目</b><ul>{items}</ul></section>'


def site_nav(date_key: str) -> str:
    return (
        '<nav>'
        '<a href="https://byzin.win/">TOP</a>'
        '<a href="https://tokyo12r.byzin.win/">TOKYO12R</a>'
        '<a href="https://nar.byzin.win/">地方競馬 Today</a>'
        f'<a href="/result{html.escape(date_key)}.html">結果</a>'
        '</nav>'
    )


def render_result_rows(race: PublicRace) -> str:
    if not race.result_rows:
        return '<div class="result-list pending">結果未確定</div>'
    items = []
    for row in race.result_rows[:3]:
        items.append(
            f"""
            <li>
              <span>{html.escape(row.rank)}着</span>
              <b>{html.escape(row.horse_number)}</b>
              <strong>{html.escape(row.horse_name)}</strong>
            </li>
            """
        )
    return f'<ol class="result-list">{"".join(items)}</ol>'


def plan_cost(sections: list[dict]) -> int:
    cost = sum(len(s["tickets"]) for s in sections) * 100
    if cost > 3000:
        raise ValueError("買い目が1レースの上限を超えています")
    return cost


def render_plan(race: PublicRace, day: dt.date) -> str:
    if day < PLAN_START:
        return ""
    reason, sections = race_plan(race, day)
    rows = "".join(
        f'<div><b>{html.escape(s["label"].replace("フォーメーション", ""))}</b>'
        f'<span>{html.escape(s["formula"])}</span><strong>{s["count"]}点</strong></div>'
        for s in sections
    )
    return (
        f'<section class="plan{"" if sections else " skip"}">'
        f'<header><b>{"買い目" if sections else "見"}</b><span>{html.escape(reason)}</span>'
        f'<strong>{plan_cost(sections):,}円</strong></header>{rows}</section>'
    )


def render_bet_outcomes(race: PublicRace, target_date: dt.date) -> str:
    if target_date >= PLAN_START and not race_plan(race, target_date)[1]:
        return ""
    outcomes = bet_outcomes(race, target_date)
    if not outcomes:
        return '<div class="bet-outcomes pending">買い目結果 未確定</div>'
    rows = []
    for outcome in outcomes:
        status = str(outcome["status"])
        status_label = {"hit": "的中", "miss": "不的中", "pending": "結果未確定"}.get(status, "結果未確定")
        amount = str(outcome.get("amount", ""))
        payout_details = outcome.get("payout_details", [])
        detail_lines = [
            f'{html.escape(str(item.get("ticket", "")))} {html.escape(str(item.get("amount", "")) or "払戻未取得")}'
            for item in payout_details
            if isinstance(item, dict)
        ]
        if status == "hit" and detail_lines:
            amount_html = f'<b>{"<br>".join(detail_lines)}</b>'
        elif status == "hit" and amount:
            amount_html = f'<b>払戻 {html.escape(amount)}</b>'
        else:
            amount_html = f'<b>{status_label}</b>'
        rows.append(
            f"""
            <li class="{html.escape(status)}">
              <span>{html.escape(str(outcome["label"]))}</span>
              <small>{int(outcome["count"])}点 / {html.escape(str(outcome["formula"]))}</small>
              {amount_html}
            </li>
            """
        )
    return f'<ul class="bet-outcomes">{"".join(rows)}</ul>'


def render_index(date_label: str, date_key: str, races: list[PublicRace], generated_at: str) -> str:
    target_date = dt.date.fromisoformat(date_key)
    venues = list(dict.fromkeys(race.venue for race in races if race.venue))
    if not races:
        body = '<section class="empty">開催情報はまだ取得できていません。</section>'
    else:
        sections = []
        tabs = []
        for index, venue in enumerate(venues):
            venue_id = f"venue-{index + 1}"
            active = "true" if index == 0 else "false"
            tabs.append(
                f"""
                <button class="venue-tab" type="button" role="tab" aria-selected="{active}" aria-controls="{venue_id}" data-venue-tab="{venue_id}">
                  <span>{html.escape(venue)}</span>
                  <small>{len([item for item in races if item.venue == venue])}R</small>
                </button>
                """
            )
            cards = []
            for race in sorted([item for item in races if item.venue == venue], key=lambda item: item.race_no):
                cards.append(
                    f"""
                    <article class="race-card">
                      <div class="race-head">
                        <span class="race-no">{html.escape(race_display_label(race))}</span>
                        <div>
                          <h3>{html.escape(race.title)}</h3>
                          <p>{html.escape(race.course)}</p>
                        </div>
                        <time>{html.escape(race.start_time)}</time>
                      </div>
                      {render_picks(race)}
                      {render_plan(race, target_date)}
                      {render_result_button(date_key, race)}
                    </article>
                    """
                )
            sections.append(
                f"""
                <section class="venue" id="{venue_id}" role="tabpanel" data-venue-panel="{venue_id}">
                  <header><h2>{html.escape(venue)}</h2><span>{len(cards)} races</span></header>
                  <div class="race-list">{"".join(cards)}</div>
                </section>
                """
            )
        body = f'<section class="venue-tabs" role="tablist">{"".join(tabs)}</section>{render_common_bets(target_date)}{"".join(sections)}'
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{SITE_TITLE}</title>
  <meta name="description" content="中央競馬の予想印と買い目を公開するTOKYO12R by ZINです。">
  <link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/assets/site.css?v={SITE_CSS_VERSION}">
  <script src="/assets/site.js" defer></script>
{GOOGLE_ANALYTICS_SCRIPT}
{ADSENSE_SCRIPT}
</head>
<body>
  <header class="topbar">
    <a class="brand" href="/">{SITE_TITLE}</a>
    {site_nav(date_key)}
  </header>
  <main>
    <section class="hero-banner" aria-label="TOKYO12R paddock banner">
      <img src="/assets/{BANNER_ASSET_NAME}" alt="">
      <div class="hero-shade"></div>
      <div class="hero-copy">
        <span>JRA Forecast</span>
        <strong>{SITE_TITLE}</strong>
      </div>
    </section>
    <section class="summary">
      <div>
        <span class="date">{html.escape(date_label)}</span>
        <p>毎開催ごとに予想情報を掲載しています。</p>
      </div>
      <div class="badge">更新 {html.escape(generated_at)}</div>
    </section>
    {body}
  </main>
  <footer>
    馬券は20歳になってから。
  </footer>
</body>
</html>
"""


def render_results(date_label: str, date_key: str, races: list[PublicRace], generated_at: str) -> str:
    target_date = dt.date.fromisoformat(date_key)
    confirmed_races = [race for race in races if race.result_rows]
    if not confirmed_races:
        body = '<section class="empty">確定結果はまだ取得できていません。</section>'
    else:
        sections = []
        venues = list(dict.fromkeys(race.venue for race in confirmed_races if race.venue))
        for venue in venues:
            cards = []
            for race in sorted([item for item in confirmed_races if item.venue == venue], key=lambda item: item.race_no):
                cards.append(
                    f"""
                    <article class="race-card result-race-card" id="{html.escape(race_anchor_id(race))}">
                      <div class="race-head">
                        <span class="race-no">{html.escape(race_display_label(race))}</span>
                        <div>
                          <h3>{html.escape(race.title)}</h3>
                          <p>{html.escape(race.course)}</p>
                        </div>
                        <time>{html.escape(race.start_time)}</time>
                      </div>
                      <div class="race-status">結果 {html.escape(race.result_status)}</div>
                      {render_result_rows(race)}
                      {render_picks(race)}
                      {render_plan(race, target_date)}
                      {render_bet_outcomes(race, target_date)}
                    </article>
                    """
                )
            sections.append(
                f"""
                <section class="result-venue">
                  <header><h2>{html.escape(venue)}</h2><span>{len(cards)} races</span></header>
                  <div class="result-race-list">{"".join(cards)}</div>
                </section>
                """
            )
        body = f'<div class="result-board">{"".join(sections)}</div>'
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>結果 {date_key} | {SITE_TITLE}</title>
  <meta name="description" content="TOKYO12Rの予想印とレース結果です。">
  <link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/assets/site.css?v={SITE_CSS_VERSION}">
{GOOGLE_ANALYTICS_SCRIPT}
{ADSENSE_SCRIPT}
</head>
<body>
  <header class="topbar">
    <a class="brand" href="https://tokyo12r.byzin.win/">TOKYO12R</a>
    {site_nav(date_key)}
  </header>
  <main>
    <section class="summary">
      <div>
        <span class="date">結果 {html.escape(date_label)}</span>
        <p>各レースの上位着順、予想印、買い目結果を掲載しています。</p>
      </div>
      <div class="badge">更新 {html.escape(generated_at)}</div>
    </section>
    {body}
  </main>
  <footer>
    馬券は20歳になってから。<br>
    <a href="https://www.jra.go.jp/">JRA公式サイト</a>
    <span>正確な情報は公式情報を参照ください。</span>
  </footer>
</body>
</html>
"""


def render_score_rows(race: PublicRace) -> str:
    if not race.runners:
        return '<div class="score-empty">全頭指数は準備中です。</div>'
    rows = []
    ranked = sorted(race.runners, key=lambda item: -item.score)
    for rank, runner in enumerate(ranked, 1):
        popularity = f"{runner.popularity_rank} 人気" if runner.popularity_rank else "-"
        rows.append(
            f"""
            <tr>
              <td>{rank}</td>
              <td>{html.escape(runner.number)}</td>
              <td>{html.escape(runner.name)}</td>
              <td><span class="score-value">{runner.score:04.1f}</span></td>
              <td>{html.escape(popularity)}</td>
            </tr>
            """
        )
    return (
        '<div class="score-table-wrap"><table class="score-table">'
        "<thead><tr><th>順位</th><th>馬番</th><th>馬名</th><th>総合力指数</th><th>人気</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def render_scores(date_label: str, date_key: str, races: list[PublicRace], generated_at: str) -> str:
    if not races:
        body = '<section class="empty">全頭指数は準備中です。</section>'
    else:
        sections = []
        venues = list(dict.fromkeys(race.venue for race in races if race.venue))
        for venue in venues:
            cards = []
            for race in sorted([item for item in races if item.venue == venue], key=lambda item: item.race_no):
                cards.append(
                    f"""
                    <article class="race-card score-race-card" id="{html.escape(race_anchor_id(race))}">
                      <div class="race-head">
                        <span class="race-no">{html.escape(race_display_label(race))}</span>
                        <div>
                          <h3>{html.escape(race.title)}</h3>
                          <p>{html.escape(race.course)}</p>
                        </div>
                        <time>{html.escape(race.start_time)}</time>
                      </div>
                      {render_score_rows(race)}
                    </article>
                    """
                )
            sections.append(
                f"""
                <section class="result-venue score-venue">
                  <header><h2>{html.escape(venue)}</h2><span>{len(cards)} races</span></header>
                  <div class="result-race-list">{"".join(cards)}</div>
                </section>
                """
            )
        body = f'<div class="result-board score-board">{"".join(sections)}</div>'
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>全頭指数 {date_key} | {SITE_TITLE}</title>
  <meta name="description" content="TOKYO12Rの開催場ごと、レースごとの全頭総合力指数一覧です。">
  <link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/assets/site.css?v={SITE_CSS_VERSION}">
{GOOGLE_ANALYTICS_SCRIPT}
{ADSENSE_SCRIPT}
</head>
<body>
  <header class="topbar">
    <a class="brand" href="https://tokyo12r.byzin.win/">TOKYO12R</a>
    {site_nav(date_key)}
  </header>
  <main>
    <section class="summary">
      <div>
        <span class="date">全頭指数 {html.escape(date_label)}</span>
        <p>開催場ごと、レースごとに全出走馬の総合力指数を一覧表示しています。</p>
      </div>
      <div class="badge">更新 {html.escape(generated_at)}</div>
    </section>
    {body}
  </main>
  <footer>
    馬券は20歳になってから。<br>
    <a href="https://www.jra.go.jp/">JRA公式サイト</a>
    <span>正確な情報は公式情報を参照ください。</span>
  </footer>
</body>
</html>
"""


def write_assets(output: Path) -> None:
    assets = output / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    banner_source = Path(__file__).resolve().parent.parent / "assets" / BANNER_ASSET_NAME
    if banner_source.exists():
        shutil.copy2(banner_source, assets / BANNER_ASSET_NAME)
    (assets / "favicon.svg").write_text(favicon_svg(), encoding="utf-8")
    (assets / "site.css").write_text(
        """
:root { --ink:#122019; --muted:#617167; --line:#dbe6df; --panel:#fff; --bg:#f4f8f3; --green:#007a3d; --deep:#004b2b; --gold:#c8a342; --accent:#16a05d; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; letter-spacing:0; }
a { color:inherit; }
.topbar { position:sticky; top:0; z-index:2; display:flex; justify-content:space-between; align-items:center; gap:16px; padding:14px 20px; background:var(--deep); color:white; border-bottom:3px solid var(--gold); }
.brand { font-weight:800; text-decoration:none; font-size:21px; }
nav { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:8px; }
nav a { text-decoration:none; border:1px solid rgba(255,255,255,.65); border-radius:6px; padding:7px 10px; font-size:13px; }
main { width:min(1180px, calc(100vw - 24px)); margin:16px auto 40px; }
.hero-banner { position:relative; min-height:210px; max-height:300px; aspect-ratio:3 / 1; overflow:hidden; border-radius:8px; border:1px solid var(--line); background:#0d3f24; }
.hero-banner img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; object-position:center 48%; }
.hero-shade { position:absolute; inset:0; background:linear-gradient(90deg, rgba(0,24,12,.76), rgba(0,24,12,.16) 58%, rgba(0,24,12,.42)); }
.hero-copy { position:absolute; left:22px; bottom:20px; display:grid; gap:6px; color:white; }
.hero-copy span { color:rgba(255,255,255,.72); font-size:12px; font-weight:800; text-transform:uppercase; }
.hero-copy strong { font-size:clamp(28px, 5vw, 54px); line-height:1; }
.summary { display:flex; justify-content:space-between; align-items:center; gap:16px; padding:16px; background:var(--panel); border:1px solid var(--line); border-radius:8px; }
.summary p { margin:4px 0 0; color:var(--muted); }
.date { font-weight:800; font-size:22px; }
.badge { white-space:nowrap; border-radius:999px; padding:8px 10px; background:#edf8ef; color:var(--deep); font-size:13px; border:1px solid #cce8d5; }
.venue-tabs { position:sticky; top:60px; z-index:1; display:flex; gap:8px; margin-top:14px; padding:10px 0; overflow-x:auto; background:var(--bg); scrollbar-width:thin; }
.venue-tab { flex:0 0 auto; display:grid; gap:2px; min-width:104px; padding:10px 14px; border:1px solid var(--line); border-radius:8px 8px 0 0; background:#fff; color:var(--ink); font:inherit; text-align:left; cursor:pointer; }
.venue-tab span { font-weight:800; white-space:nowrap; }
.venue-tab small { color:var(--muted); font-size:12px; }
.venue-tab[aria-selected="true"] { border-color:var(--green); background:var(--green); color:#fff; box-shadow:inset 0 -3px 0 var(--gold); }
.venue-tab[aria-selected="true"] small { color:#e5f5eb; }
.common-bets { display:flex; flex-wrap:wrap; align-items:center; gap:7px 10px; margin-top:6px; padding:8px 10px; border:1px solid var(--line); border-radius:7px; background:#fff; color:var(--muted); font-size:12px; line-height:1.45; }
.common-bets b { color:var(--deep); font-size:12px; }
.common-bets ul { display:flex; flex-wrap:wrap; gap:6px 10px; margin:0; padding:0; list-style:none; }
.common-bets li { display:flex; align-items:center; gap:4px; }
.common-bets strong { color:var(--ink); font-weight:800; }
.common-bets em { color:var(--deep); font-style:normal; font-weight:800; white-space:nowrap; }
.venue { margin-top:14px; background:var(--panel); border:1px solid var(--line); border-radius:8px; overflow:hidden; }
.venue > header { display:flex; justify-content:space-between; align-items:center; padding:12px 14px; border-bottom:1px solid var(--line); background:#f9fcfa; }
.venue h2 { margin:0; font-size:18px; }
.venue header span { color:var(--muted); font-size:13px; }
.race-list { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:1px; background:var(--line); }
.race-card { padding:13px; background:white; min-height:246px; scroll-margin-top:82px; }
.result-race-card { min-height:auto; scroll-margin-top:96px; }
.race-head { display:grid; grid-template-columns:auto minmax(0,1fr) auto; gap:9px; align-items:start; }
.race-head > div { min-width:0; overflow-wrap:anywhere; }
.race-no { display:inline-grid; place-items:center; min-width:38px; height:30px; padding:0 10px; white-space:nowrap; font-size:14px; border-radius:6px; background:var(--green); color:white; font-weight:800; }
.race-head h3 { margin:0; font-size:15px; line-height:1.35; }
.race-head p { margin:4px 0 0; color:var(--muted); font-size:12px; line-height:1.4; }
.race-head time { color:var(--deep); font-weight:800; white-space:nowrap; }
.picks { display:grid; gap:6px; margin:12px 0 0; padding:0; list-style:none; }
.picks li { display:grid; grid-template-columns:30px 28px minmax(0,1fr); gap:7px; align-items:center; padding:7px; border:1px solid #d6eadc; border-radius:7px; background:#f8fcf9; }
.pick-line { min-width:0; display:grid; grid-template-columns:minmax(0,1fr) auto auto; align-items:start; gap:6px; }
.picks b { min-width:0; overflow:visible; text-overflow:clip; white-space:normal; overflow-wrap:anywhere; line-height:1.35; }
.pick-horse-no { display:grid; place-items:center; width:26px; height:26px; border-radius:5px; background:#fff; border:1px solid #cce8d5; color:var(--deep); font-weight:900; font-size:13px; }
.pick-horse-no.is-empty { visibility:hidden; }
.pick-score { border:1px solid #d9c58b; border-radius:999px; padding:3px 6px; background:#fff8df; color:#6b5000; font-size:11px; font-weight:900; white-space:nowrap; font-variant-numeric:tabular-nums; }
.popularity { flex:0 0 auto; border:1px solid #cce8d5; border-radius:999px; padding:3px 6px; background:white; color:var(--deep); font-size:11px; font-weight:800; white-space:nowrap; }
.mark { display:grid; place-items:center; width:28px; height:28px; border-radius:50%; background:var(--green); color:white; font-weight:900; }
.race-actions { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-top:10px; }
.race-list .race-card { display:flex; flex-direction:column; min-width:0; }
.race-list .picks { margin-bottom:auto; }
.plan { margin-top:12px; font-size:13px; border-top:2px solid var(--green); font-variant-numeric:tabular-nums; }
.plan header,.plan div { display:grid; grid-template-columns:auto 1fr auto; gap:8px; align-items:center; padding:7px 8px; }
.plan header { color:var(--deep); background:#e9f5eb; }
.plan header span { font-size:12px; }
.plan header strong { font-size:15px; }
.plan div { border-bottom:1px solid var(--line); }
.plan div span { overflow-wrap:anywhere; }
.plan.skip { border-color:#7695aa; }
.plan.skip header { background:#e8eff4; color:#354f63; }
.plan.skip b { background:#506f87; color:white; padding:2px 7px; border-radius:4px; }
.source-link { display:inline-block; text-decoration:none; border:1px solid #d8a325; border-radius:6px; padding:7px 10px; background:#fff1bd; color:#7a5600; font-size:13px; font-weight:800; }
.result-link.disabled { border-color:#d6dbe1; background:#eef1f4; color:#8d96a1; cursor:not-allowed; pointer-events:none; }
.score-link { border-color:#bfd8ed; background:#eef7ff; color:#0b527c; }
.result-board { display:grid; grid-template-columns:1fr; gap:14px; margin-top:14px; }
.result-venue { background:var(--panel); border:1px solid var(--line); border-radius:8px; overflow:hidden; }
.result-venue > header { display:flex; justify-content:space-between; align-items:center; padding:12px 14px; border-bottom:1px solid var(--line); background:#f9fcfa; }
.result-venue h2 { margin:0; font-size:18px; }
.result-venue header span { color:var(--muted); font-size:13px; }
.result-race-list { display:grid; grid-template-columns:1fr; gap:1px; background:var(--line); }
.score-race-card { scroll-margin-top:96px; }
.score-table-wrap { margin-top:12px; overflow-x:auto; border:1px solid #d6eadc; border-radius:7px; background:white; }
.score-table { width:100%; border-collapse:collapse; min-width:520px; font-size:13px; }
.score-table th, .score-table td { padding:8px 9px; border-bottom:1px solid #e4eee8; text-align:left; vertical-align:middle; }
.score-table th { background:#f8fcf9; color:var(--muted); font-size:12px; font-weight:800; white-space:nowrap; }
.score-table td:nth-child(1), .score-table td:nth-child(2), .score-table td:nth-child(4), .score-table td:nth-child(5) { white-space:nowrap; }
.score-value { display:inline-grid; place-items:center; min-width:44px; border:1px solid #d9c58b; border-radius:999px; padding:3px 7px; background:#fff8df; color:#6b5000; font-size:12px; font-weight:900; font-variant-numeric:tabular-nums; }
.score-empty { margin-top:12px; border:1px solid #d6dbe1; border-radius:7px; padding:10px; background:#f4f6f8; color:var(--muted); font-size:13px; font-weight:800; }
.race-status { display:inline-flex; width:max-content; margin-top:10px; border:1px solid #cce8d5; border-radius:999px; padding:3px 8px; background:#f8fcf9; color:var(--deep); font-size:12px; font-weight:800; }
.result-list { display:grid; gap:6px; margin:12px 0 0; padding:0; list-style:none; }
.result-list li { display:grid; grid-template-columns:42px 28px minmax(0, 1fr); gap:8px; align-items:center; padding:8px; border:1px solid #d6eadc; border-radius:7px; background:#f8fcf9; }
.result-list span { color:var(--deep); font-weight:800; }
.result-list b { display:grid; place-items:center; min-width:24px; height:24px; border-radius:5px; background:var(--green); color:white; }
.result-list strong { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.result-list.pending { margin-top:12px; padding:12px; border:1px solid #d6dbe1; border-radius:7px; background:#f1f5f9; color:#475569; font-weight:800; }
.bet-outcomes { display:grid; gap:7px; margin:12px 0 0; padding:0; list-style:none; }
.bet-outcomes li { display:grid; grid-template-columns:minmax(0, 1fr) auto; gap:4px 10px; align-items:center; padding:9px; border-radius:7px; font-size:12px; }
.bet-outcomes span { font-weight:800; }
.bet-outcomes small { grid-column:1; color:inherit; opacity:.78; }
.bet-outcomes b { grid-row:1 / span 2; grid-column:2; white-space:nowrap; font-size:14px; }
.bet-outcomes li.hit { border:1px solid #f2b866; background:#fff3d6; color:#6f3d00; }
.bet-outcomes li.hit b { color:#b45309; }
.bet-outcomes li.miss { border:1px solid #cbd5e1; background:#e5e7eb; color:#374151; }
.bet-outcomes li.pending, .bet-outcomes.pending { border:1px solid #d6dbe1; background:#f1f5f9; color:#64748b; }
.muted, .empty { color:var(--muted); }
.empty { margin-top:14px; padding:28px; background:white; border:1px solid var(--line); border-radius:8px; text-align:center; }
footer { width:min(1180px, calc(100vw - 24px)); margin:0 auto 32px; color:var(--muted); font-size:12px; line-height:1.7; }
@media (max-width:980px) { .race-list { grid-template-columns:repeat(2, minmax(0, 1fr)); } }
@media (max-width:640px) { .topbar { position:static; } .topbar,.summary { align-items:flex-start; flex-direction:column; } nav { width:100%; justify-content:stretch; } nav a { flex:1 1 46%; text-align:center; } .hero-banner { min-height:180px; aspect-ratio:16 / 9; } .hero-copy { left:16px; bottom:16px; } .venue-tabs { top:0; z-index:3; margin-inline:-12px; padding-inline:12px; border-bottom:1px solid var(--line); } .venue-tab { min-width:92px; padding:9px 12px; } .race-list { grid-template-columns:1fr; } .race-card, .result-race-card { scroll-margin-top:72px; } .bet-outcomes li { grid-template-columns:1fr; } .bet-outcomes small, .bet-outcomes b { grid-column:auto; grid-row:auto; } }
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (assets / "site.js").write_text(
        """
(() => {
  const tabs = Array.from(document.querySelectorAll("[data-venue-tab]"));
  const panels = Array.from(document.querySelectorAll("[data-venue-panel]"));
  if (!tabs.length || !panels.length) return;

  const activate = (id, updateHash = true) => {
    tabs.forEach((tab) => {
      const selected = tab.dataset.venueTab === id;
      tab.setAttribute("aria-selected", selected ? "true" : "false");
    });
    panels.forEach((panel) => {
      panel.hidden = panel.dataset.venuePanel !== id;
    });
    if (updateHash) {
      history.replaceState(null, "", `#${id}`);
    }
  };

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => activate(tab.dataset.venueTab));
  });

  const initial = location.hash.slice(1);
  const initialTab = tabs.find((tab) => tab.dataset.venueTab === initial) || tabs[0];
  activate(initialTab.dataset.venueTab, Boolean(initial));
})();
""".strip()
        + "\n",
        encoding="utf-8",
    )


def generate(
    output: Path,
    target_date: dt.date,
    races: list[PublicRace],
    generated_at: str,
    oci_data_output: Path | None = None,
) -> None:
    date_label = target_date.strftime("%Y/%m/%d")
    date_key = target_date.strftime("%Y%m%d")
    if output.exists():
        for child in output.iterdir():
            if child.is_file() and re.fullmatch(r"(?:result|scores|public-data)\d{8}\.(?:html|json)", child.name):
                continue
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    output.mkdir(parents=True, exist_ok=True)
    write_assets(output)
    payload = public_payload(target_date, generated_at, races)
    (output / "index.html").write_text(render_index(date_label, date_key, races, generated_at), encoding="utf-8")
    (output / f"result{date_key}.html").write_text(render_results(date_label, date_key, races, generated_at), encoding="utf-8")
    (output / f"scores{date_key}.html").write_text(render_scores(date_label, date_key, races, generated_at), encoding="utf-8")
    (output / f"public-data{date_key}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if oci_data_output is not None:
        oci_data_output.parent.mkdir(parents=True, exist_ok=True)
        oci_data_output.write_text(
            json.dumps(oci_payload(target_date, generated_at, races), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    (output / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
    (output / "sitemap.xml").write_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://tokyo12r.byzin.win/</loc>
    <lastmod>{target_date.isoformat()}</lastmod>
  </url>
  <url>
    <loc>https://tokyo12r.byzin.win/result{date_key}.html</loc>
    <lastmod>{target_date.isoformat()}</lastmod>
  </url>
  <url>
    <loc>https://tokyo12r.byzin.win/scores{date_key}.html</loc>
    <lastmod>{target_date.isoformat()}</lastmod>
  </url>
</urlset>
""",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="site-dist")
    parser.add_argument("--date", default=dt.datetime.now(JST).date().isoformat())
    parser.add_argument("--input", type=Path, help="sanitized public JSON generated earlier")
    parser.add_argument("--oci-data-output", type=Path, help="private OCI JSON output with runners and bloodline fields")
    parser.add_argument("--fetch-official", action="store_true", help="fetch current JRA official race card HTML")
    parser.add_argument("--fetch-days", type=int, default=4, help="number of days to scan when --fetch-official is used")
    parser.add_argument("--delay", type=float, default=1.2, help="seconds between official JRA requests")
    args = parser.parse_args()

    target_date = dt.date.fromisoformat(args.date)
    output = Path(args.output)
    generated_at = dt.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")
    if args.fetch_official:
        target_date, races = fetch_next_available_races(target_date, args.delay, max(1, args.fetch_days))
        previous_path = output / f"public-data{target_date.strftime('%Y%m%d')}.json"
        previous_races, _ = load_public_payload(previous_path if previous_path.exists() else None, target_date)
        freeze_started_predictions(races, previous_races, target_date)
        blended_races = sum(bool(race.picks and race.picks[0].note == TIME_BLEND_NOTE) for race in races)
        print(f"Time blend applied to {blended_races}/{len(races)} races for {target_date}", flush=True)
    else:
        races, loaded_generated_at = load_public_payload(args.input, target_date)
        generated_at = loaded_generated_at or generated_at
    generate(output, target_date, races, generated_at, args.oci_data_output)
    print(f"Generated {len(races)} races into {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
