"""Hakee Jyväskylän opiskelijaravintoloiden lounaslistat ja arvioi annosten energian.

Lähteet:
  - Semma (yliopisto): menu-block-summaries + reseptikohtaiset ravintoarvot
  - Juvenes (JAMK): Jamix-rajapinta, annoskoot mutta ei ravintoarvoja -> arvio
  - Sodexo (Nova): päiväkohtainen JSON, ravintoarvot resepteittäin

Tulos kirjoitetaan tiedostoon site/menus.json. Ei ulkoisia riippuvuuksia.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo("Europe/Helsinki")
except Exception:  # Windows ilman tzdataa
    TZ = timezone(timedelta(hours=2))

DAYS_AHEAD = 6
MAX_PRICE = 5.90  # kalliimmat (esim. ilman opiskelijahintaa olevat) annokset jätetään pois
OUT = Path(__file__).parent / "site" / "menus.json"
UA = {"User-Agent": "jkl-lounas/1.0 (opiskelijan lounashaku)"}

SEMMA_BLOCK = 14204
SEMMA_SKIP = {"Normaalikoulu", "Kvarkki"}  # koulu- ja henkilöstöravintola
JAMIX_CUSTOMER = 93077
JAMIX_KITCHENS = [60, 61]  # 60 = Twist + Curve, 61 = Cube
SODEXO = [("Nova", 3255987, "https://www.sodexo.fi/ravintolat/ravintola-nova")]

WEEKDAYS = ["Maanantai", "Tiistai", "Keskiviikko", "Torstai", "Perjantai", "Lauantai", "Sunnuntai"]
SKIP_LINE = re.compile(r"jälki|aamiai|aamupala|brekkie|puurobaari", re.I)
SKIP_MEAL = re.compile(r"puuro", re.I)


# ---------------------------------------------------------------- HTTP

def get_json(url: str, retries: int = 4):
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            if attempt == retries:
                print(f"  VIRHE {url}: {e}", file=sys.stderr)
                return None
            time.sleep(2 * (attempt + 1))


# ---------------------------------------------------------------- arviot

# (regex, kcal/100 g, proteiini/100 g) – ensimmäinen osuma voittaa
HEURISTICS = [
    (r"keitto", 60, 3),
    (r"pyttipannu", 150, 7),
    (r"patonki|pita|bagel|toast|wrap|tortilla|sämpylä", 250, 11),
    (r"ranskalai|lohkoperun", 230, 3),
    (r"hampurilai|burger|brg\b", 250, 12),
    (r"pizza|pinsa", 230, 10),
    (r"kiovan", 260, 14),
    (r"nugget", 250, 13),
    (r"lasagne", 150, 8),
    (r"kiusaus|laatikko|paistos|vuoka", 140, 6),
    (r"stroganoff|pata\b|pataa|muhennos", 130, 9),
    (r"kebab", 200, 12),
    (r"makkara|nakk|chorizo", 230, 9),
    (r"koipi|reisi", 150, 15),  # luullinen paino
    (r"pasta|makaroni|spagetti|nuudel", 160, 6),
    (r"tofu|seitan|härkis|papu|linssi|kikherne|falafel|kasvis|vege", 120, 6),
    (r"lohi|kirjolohi|muikku", 190, 18),
    (r"kala|seiti|turska|ahven|kampela", 150, 14),
    (r"broiler|kana|kalkkun|koipi", 170, 18),
    (r"vega\w* mureke|kasvismureke", 150, 10),
    (r"jauheliha|liha|possu|porsa|nauta|härkä|lammas|pihvi|kinkku|paisti|mureke", 180, 15),
    (r"silli", 180, 9),
    (r"ohukai|lettu|pannukak", 180, 6),
    (r"majoneesi|aioli|dippi|bearnaise", 350, 1),
    (r"kermaviili|jogurtti|smetana|tsatsiki|gurtti", 120, 3),
    (r"kastike", 110, 3),
    (r"salaatti|rosolli", 90, 2),
    (r"herne", 80, 5),
    (r"muusi|sose", 90, 2),
    (r"paahd\w* \w*perun|lohko", 130, 2),
    (r"perun", 80, 2),
    (r"riisi", 130, 3),
]

SIDE = re.compile(r"perun|muusi|sose|riisi|nuudel|ranskalai|bulgur|couscous|ohra", re.I)
SAUCE = re.compile(r"kastik|majoneesi|aioli|dippi|kermaviili|jogurtti|smetana|tsatsiki|gurtti|raita|bearnaise|relish|voi\b", re.I)
SMALL = re.compile(r"hillo|puoluk|survos|ketsupp|sipulia|sinappi|chutney|pesto", re.I)
EXCLUDE = re.compile(r"kasvislisäke|salaattipöytä|salaatti$|leipä|valinnaista proteiin|saatavilla|kysyttäessä|^linja \d", re.I)
SOUP = re.compile(r"keitto", re.I)
TOPPING = re.compile(r"raejuusto|kananmuna|kananmunaa", re.I)
DESSERT = re.compile(r"torttu|glög|kakku|kiisseli|jälkiruo|pulla\b|keksi|vispipuuro|mehu\b|kahvi\b|leivos|jäätelö", re.I)

PLATE_MAX_G = 650      # tavallisen annoksen arvioitujen osien yläraja grammoina
BUFFET_MIN = 6         # näin monta osaa (jälkiruoat pois lukien) => noutopöytä
BUFFET_PLATE_G = 550   # noutopöydästä otetun lautasen arvioitu paino
BUFFET_MAIN_G = 150    # noutopöydän pääruoka (esim. kinkku) ennen skaalausta


def heuristic(name: str):
    n = name.lower()
    for pat, kcal, prot in HEURISTICS:
        if re.search(pat, n):
            return kcal, prot
    return 150, 7


def default_grams(name: str, is_main: bool, has_side: bool) -> int:
    if is_main:
        if SOUP.search(name):
            return 350
        return 220 if has_side else 320
    if TOPPING.search(name):
        return 50
    if SMALL.search(name):
        return 25
    if SAUCE.search(name):
        return 50
    if SIDE.search(name):
        return 150
    return 100


EXTRA_KEYS = ("fat", "carbs", "salt")  # rasva, hiilihydraatit, suola (g / 100 g)


def build_meal(components_raw):
    """components_raw: [(name, kcal100|None, protein100|None, grams|None[, extra])]

    extra = {"fat": .., "carbs": .., "salt": ..} g / 100 g, jos ravintola ilmoittaa ne.
    Rasvalle, hiilihydraateille ja suolalle ei tehdä arvioita: puuttuva arvo jää tyhjäksi.
    """
    comps = [tuple(c) + (None,) * (5 - len(c)) for c in components_raw if c[0] and not EXCLUDE.search(c[0])]
    # jälkiruoat ja juomat pois (paitsi jos ne ovat koko annos)
    comps = comps[:1] + [c for c in comps[1:] if not DESSERT.search(c[0])]
    if not comps:
        return None
    buffet = len(comps) >= BUFFET_MIN
    if buffet:
        # noutopöytä: pääruoaksi proteiinipitoisin osa (esim. kinkku), ei listan ensimmäinen salaatti
        def prot_of(c):
            return c[2] if c[2] is not None else heuristic(c[0])[1]
        top = max(range(len(comps)), key=lambda i: prot_of(comps[i]))
        comps = [comps[top]] + comps[:top] + comps[top + 1:]
    has_side = any(SIDE.search(c[0]) for c in comps[1:])

    grams = []
    for i, c in enumerate(comps):
        if c[3] and not buffet:
            grams.append(c[3])
        elif buffet:
            grams.append(BUFFET_MAIN_G if i == 0 else default_grams(c[0], False, has_side))
        else:
            grams.append(default_grams(c[0], i == 0, has_side))
    # Lautaselle mahtuu rajallisesti: jos oletusmäärien summa ylittää rajan, kaikkia arvioituja
    # määriä pienennetään samassa suhteessa.
    limit = BUFFET_PLATE_G if buffet else PLATE_MAX_G
    # Noutopöydässä ravintolan grammat (esim. Jamixin 5 g kinkkua) eivät kuvaa lautasta, joten skaalataan kaikki.
    given = [bool(c[3]) and not buffet for c in comps]
    fixed = sum(g for g, k in zip(grams, given) if k)
    flexible = sum(g for g, k in zip(grams, given) if not k)
    if flexible and fixed + flexible > limit:
        f = max(limit - fixed, 0) / flexible
        grams = [g if k else max(5, round(g * f / 5) * 5) for g, k in zip(grams, given)]

    out, kcal_sum, prot_sum, estimated = [], 0.0, 0.0, buffet
    extra_sum = {k: 0.0 for k in EXTRA_KEYS}
    extra_missing = {k: False for k in EXTRA_KEYS}
    for (name, kcal100, prot100, _, extra), g in zip(comps, grams):
        est = False
        if kcal100 is None:
            kcal100, prot100 = heuristic(name)
            est = True
        if prot100 is None:
            prot100 = heuristic(name)[1]
        kcal_sum += kcal100 * g / 100
        prot_sum += prot100 * g / 100
        estimated |= est
        comp = {"name": name, "grams": g, "kcal100": round(kcal100), "protein100": round(prot100, 1), "estimated": est}
        for k in EXTRA_KEYS:
            v = (extra or {}).get(k) if not est else None
            comp[k + "100"] = round(v, 2) if v is not None else None
            if v is None:
                extra_missing[k] = True
            else:
                extra_sum[k] += v * g / 100
        out.append(comp)
    meal = {"components": out, "kcal": round(kcal_sum), "protein": round(prot_sum), "estimated": estimated}
    if buffet:
        meal["buffet"] = True
    for k in EXTRA_KEYS:
        # summa vain jos ainakin yhdellä osalla on arvo; "partial" kertoo että osa puuttuu
        has_any = any(c[k + "100"] is not None for c in out)
        meal[k] = round(extra_sum[k], 1) if has_any else None
        meal[k + "Partial"] = has_any and extra_missing[k]
    return meal


# ---------------------------------------------------------------- Semma

_recipe_cache: dict[int, dict | None] = {}


def semma_recipe(rid: int):
    if rid in _recipe_cache:
        return _recipe_cache[rid]
    j = get_json(f"https://www.semma.fi/menuapi/recipes/{rid}?language=fi")
    vals = {}
    if j:
        for v in j.get("nutritionalValues") or []:
            vals[v.get("name")] = v.get("amount")
    _recipe_cache[rid] = vals or None
    return _recipe_cache[rid]


def fetch_semma(d: date):
    data = get_json(
        f"https://www.semma.fi/menuapi/menu-block-summaries?blockId={SEMMA_BLOCK}&language=fi&date={d.isoformat()}T10:00:00.000Z"
    )
    if not data:
        return []
    # haetaan kaikki reseptit rinnakkain
    rids = {
        m["recipeId"]
        for r in data
        for p in ((r.get("dayMenu") or {}).get("menuPackages") or [])
        for m in p.get("meals") or []
        if m.get("recipeId")
    }
    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(semma_recipe, rids - set(_recipe_cache)))

    meals = []
    for r in data:
        rest = r.get("restaurant") or {}
        name = (rest.get("name") or "").replace("Ravintola ", "").replace("Kahvila ", "").replace("Henkilöstöravintola ", "")
        if name in SEMMA_SKIP:
            continue
        dm = r.get("dayMenu") or {}
        if not dm.get("date", "").startswith(d.isoformat()):
            continue
        for p in dm.get("menuPackages") or []:
            line = (p.get("name") or "").strip()
            if SKIP_LINE.search(line) or not p.get("meals"):
                continue
            raw = []
            for m in p["meals"]:
                nv = semma_recipe(m["recipeId"]) if m.get("recipeId") else None
                nv = nv or {}
                extra = {"fat": nv.get("Fat"), "carbs": nv.get("Carbohydrates"), "salt": nv.get("Salt")}
                raw.append((m["name"].strip(), nv.get("EnergyKcal"), nv.get("Protein"), None, extra))
            if SKIP_MEAL.search(raw[0][0]):
                continue
            meal = build_meal(raw)
            if not meal:
                continue
            meal.update(
                restaurant=name,
                operator="Semma",
                campus=r.get("locationName") or "",
                line=line,
                hours=rest.get("lunchHours") or "",
                price="",
                url="https://www.semma.fi" + (rest.get("url") or "/"),
            )
            meals.append(meal)
    # sama linja voi toistua (esim. Rentukka listaa saman ruoan kahdesti)
    seen, uniq = set(), []
    for m in meals:
        key = (m["restaurant"], tuple(c["name"] for c in m["components"]))
        if key not in seen:
            seen.add(key)
            uniq.append(m)
    return uniq


# ---------------------------------------------------------------- Juvenes / Jamix

JAMIX_NAMES = {"Ravintola Twist": "Twist", "Cafe Curve": "Curve", "Ravintola Cube": "Cube", "My choice": "Cube"}
JAMIX_URL = {"Twist": "https://juvenes.fi/twist/", "Curve": "https://juvenes.fi/curve/", "Cube": "https://juvenes.fi/cube/"}


def fetch_jamix(d: date):
    ds = d.strftime("%Y%m%d")
    meals = []
    for k in JAMIX_KITCHENS:
        data = get_json(
            f"https://fi.jamix.cloud/apps/menuservice/rest/haku/menu/{JAMIX_CUSTOMER}/{k}?lang=fi&date={ds}&date2={ds}"
        )
        for kitchen in data or []:
            for mt in kitchen.get("menuTypes") or []:
                rname = JAMIX_NAMES.get(mt.get("menuTypeName"))
                if not rname:
                    continue
                for menu in mt.get("menus") or []:
                    for day in menu.get("days") or []:
                        if str(day.get("date")) != ds:
                            continue
                        for opt in day.get("mealoptions") or []:
                            line = (opt.get("name") or "").strip()
                            if SKIP_LINE.search(line):
                                continue
                            raw = [
                                ((i.get("name") or "").strip(), None, None, i.get("portionSize") or None)
                                for i in opt.get("menuItems") or []
                            ]
                            if not raw or SKIP_MEAL.search(raw[0][0]):
                                continue
                            meal = build_meal(raw)
                            if not meal:
                                continue
                            meal.update(
                                restaurant=rname,
                                operator="Juvenes",
                                campus="JAMK",
                                line=line.title() if line.isupper() else line,
                                hours="",
                                price="",
                                url=JAMIX_URL[rname],
                            )
                            meals.append(meal)
    return meals


# ---------------------------------------------------------------- Sodexo

def _sodexo_nutrients(s: str | None):
    """Muoto: "Energia kj/Energia kj: 181.46 kj | Rasva/Rasva: 1.80 rasva | Rasva, tyydyttyneet/...: 0.80 | ..."."""
    if not s:
        return None, None, None

    def num(pattern):
        m = re.search(pattern, s)
        return float(m.group(1)) if m else None

    kj = num(r"Energia kj[^:]*:\s*([\d.]+)")
    kcal = num(r"Energia kcal[^:]*:\s*([\d.]+)")
    e = kcal if kcal is not None else (kj / 4.184 if kj is not None else None)
    extra = {
        "fat": num(r"(?:^|\|)\s*Rasva/[^:]*:\s*([\d.]+)"),  # ei "Rasva, tyydyttyneet"
        "carbs": num(r"Hiilihydraatit/[^:]*:\s*([\d.]+)"),
        "salt": num(r"Suola/[^:]*:\s*([\d.]+)"),
    }
    return e, num(r"Proteiini[^:]*:\s*([\d.]+)"), extra


def _stem(w: str) -> str:
    return re.sub(r"[^a-zåäö]", "", w.lower())[:6]


def fetch_sodexo(d: date):
    meals = []
    for name, rid, url in SODEXO:
        data = get_json(f"https://www.sodexo.fi/ruokalistat/output/daily_json/{rid}/{d.isoformat()}")
        if not data:
            continue
        for c in (data.get("courses") or {}).values():
            line = (c.get("category") or "").strip()
            title = (c.get("title_fi") or "").strip()
            if SKIP_LINE.search(line) or SKIP_MEAL.search(title):
                continue
            # Hinta muotoa "10,90 € / 3,10 €" (normaali / opiskelija) tai pelkkä "10,90 €".
            # Halvin hinta on opiskelijan hinta; jos sekin ylittää rajan, annos jätetään pois.
            prices = [float(p.replace(",", ".")) for p in re.findall(r"\d+,\d{2}", c.get("price") or "")]
            student_price = min(prices) if prices else None
            if student_price is not None and student_price > MAX_PRICE:
                continue
            recipes = [v for v in (c.get("recipes") or {}).values() if isinstance(v, dict) and (v.get("name") or "").strip()]
            title_stems = {_stem(w) for w in re.split(r"[\s/,\-]+", title) if len(w) > 3}
            is_extra = lambda nm: bool(SIDE.search(nm) or SAUCE.search(nm) or SMALL.search(nm) or TOPPING.search(nm))
            raw = []
            if recipes:
                main, extras = None, []
                for r in recipes:
                    nm = r["name"].strip()
                    e, p, ex = _sodexo_nutrients(r.get("nutrients"))
                    if is_extra(nm):
                        extras.append((nm, e, p, None, ex))
                    elif main is None:
                        main = (nm, e, p, None, ex)
                    elif "/" not in title and any(_stem(w) in title_stems for w in nm.split() if len(w) > 3):
                        # toinen otsikossa mainittu osa (ei vaihtoehtoinen pääruoka eikä alaresepti)
                        extras.append((nm, e, p, 80, ex))
                raw = ([main] if main else []) + extras
            if not raw or (raw and is_extra(raw[0][0]) and not recipes):
                pieces = [p.strip() for p in re.split(r"\n|,| ja ", title) if p.strip()]
                raw = [(p, None, None, None) for p in pieces]
            meal = build_meal(raw)
            if not meal:
                continue
            meal.update(
                restaurant=name,
                operator="Sodexo",
                campus="Sairaala Nova",
                line=line,
                hours="",
                price=f"{student_price:.2f} €".replace(".", ",") if student_price is not None else "",
                title=title.replace("\n", ", "),
                url=url,
            )
            meals.append(meal)
    return meals


# ---------------------------------------------------------------- main

SOURCES = [("semma", fetch_semma), ("jamix", fetch_jamix), ("sodexo", fetch_sodexo)]
JAMIX_RESTAURANTS = set(JAMIX_NAMES.values())
SODEXO_RESTAURANTS = {name for name, _, _ in SODEXO}


def source_of(meal) -> str:
    if meal.get("source"):
        return meal["source"]
    r = meal.get("restaurant")
    return "jamix" if r in JAMIX_RESTAURANTS else "sodexo" if r in SODEXO_RESTAURANTS else "semma"


def load_previous() -> dict:
    """Edellinen menus.json päivämäärittäin, jotta tilapäisesti epäonnistunut lähde ei tyhjennä listaa."""
    try:
        data = json.loads(OUT.read_text(encoding="utf-8"))
        return {d["date"]: d["meals"] for d in data.get("days", [])}
    except Exception:  # noqa: BLE001
        return {}


def main():
    today = datetime.now(TZ).date()
    previous = load_previous()
    days = []
    for i in range(DAYS_AHEAD + 1):
        d = today + timedelta(days=i)
        print(f"{d} ...", file=sys.stderr)
        meals = []
        for src, fetch in SOURCES:
            got = fetch(d)
            for m in got:
                m["source"] = src
            if not got:
                # Lähde ei palauttanut mitään (esim. aikakatkaisu GitHubin palvelimelta):
                # pidetään edellisen haun ateriat tälle päivälle, jos niitä oli.
                old = [m for m in previous.get(d.isoformat(), []) if source_of(m) == src]
                if old:
                    print(f"::warning::{src} {d}: ei vastausta, käytetään edellistä hakua ({len(old)} ateriaa)", file=sys.stderr)
                    got = old
            meals += got
        if not meals:
            continue
        meals.sort(key=lambda m: m["kcal"], reverse=True)
        days.append({"date": d.isoformat(), "weekday": WEEKDAYS[d.weekday()], "meals": meals})
        print(f"  {len(meals)} ateriaa", file=sys.stderr)

    if not days:
        print("Yhtään listaa ei saatu – jätetään vanha tiedosto ennalleen.", file=sys.stderr)
        sys.exit(1)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({"generated": datetime.now(TZ).isoformat(timespec="minutes"), "days": days}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"Kirjoitettu {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
