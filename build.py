#!/usr/bin/env python3
"""
News Signals — builds feed.json from GDELT GKG 2.1 15-minute files.

Each run:
  1. downloads any new 15-minute GKG files (English web news) since the last run,
  2. keeps a rolling 48-hour store of compact article records,
  3. groups the last 24 hours of articles into stories,
  4. grades each story on five manipulation signals,
  5. writes site/feed.json for the page to read.

Usage: python build.py --state STATE_DIR --out SITE_DIR [--sample FILE.jsonl]
"""
import argparse, bisect, gzip, html, io, json, math, os, re, sys, time, zipfile
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

BASE = "http://data.gdeltproject.org/gdeltv2/"
DOMAIN_COUNTRY_URL = ("http://data.gdeltproject.org/blog/2018-news-outlets-by-country-may2018-update/"
                      "MASTER-GDELTDOMAINSBYCOUNTRY-MAY2018.TXT")
STORE_HOURS = 48
WINDOW_HOURS = 24
MAX_FILES_PER_RUN = 110       # ~27 hours of 15-minute files on a cold start
MIN_DOMAINS = 3               # a "story" needs at least this many different outlets
TITLE_RE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)

# ---------------------------------------------------------------- word lists
STOP = set("""a about above after again against all am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have having he her
here hers herself him himself his how i if in into is it its itself just me more most my myself no nor not now of off
on once only or other our ours ourselves out over own same she should so some such than that the their theirs them
themselves then there these they this those through to too under until up very was we were what when where which while
who whom why will with would you your yours yourself yourselves s t don amid via per vs new news says said say live
update updates latest video watch photos today report reports week year years day days first one two three four five
mr ms dr us u k back get gets got make makes made take takes set sets amp 2025 2026 2027 also may could would will
like time times know see""".split())

EMOTION_WORDS = set("""outrage outraged furious fury shocking shock shocked horrifying horror terrifying terror chaos
chaotic slams slammed blasts blasted rips destroys destroyed meltdown disaster catastrophe catastrophic nightmare
disgusting disgrace disgraceful humiliating humiliated brutal savage explosive bombshell scandal panic fear fears
fearing alarming alarm devastating devastated crisis furor backlash fumes erupts erupted unhinged insane crazy
evil sick vile slaughter massacre doom doomed apocalypse betrayal betrayed""".split())

ATTRIBUTION_WORDS = set("""reportedly allegedly alleged claims claimed claim sources source insiders insider
rumor rumors rumoured rumored leaked leak unconfirmed speculation purportedly supposedly experts""".split())
ATTRIBUTION_PHRASES = ["according to", "sources say", "sources said", "people familiar", "it is claimed",
                       "is said to", "are said to", "could be", "may have"]

USTHEM_WORDS = set("""enemy enemies traitor traitors treason regime puppet puppets elites elite globalist globalists
radical radicals extremist extremists patriots patriot invasion invaders betray betrayal propaganda
woke thugs terrorists terrorist tyrant tyranny dictator junta warmonger warmongers""".split())
URGENCY_PHRASES = ["before it's too late", "must see", "share this", "wake up", "they don't want you",
                   "you won't believe", "what they", "act now", "urgent", "breaking:"]

# Outlets funded or controlled by a national government (state-affiliated). Kept deliberately
# even-handed: includes government-funded broadcasters from every side, not just adversaries.
STATE_MEDIA = {
    "rt.com": "Russia", "sputniknews.com": "Russia", "sputnikglobe.com": "Russia", "tass.com": "Russia",
    "tass.ru": "Russia", "ria.ru": "Russia", "rg.ru": "Russia",
    "cgtn.com": "China", "xinhuanet.com": "China", "news.cn": "China", "globaltimes.cn": "China",
    "chinadaily.com.cn": "China", "people.cn": "China", "ecns.cn": "China", "cctv.com": "China",
    "presstv.ir": "Iran", "presstv.com": "Iran", "irna.ir": "Iran", "tehrantimes.com": "Iran", "mehrnews.com": "Iran",
    "tasnimnews.com": "Iran", "kcna.kp": "North Korea", "telesurtv.net": "Venezuela", "telesurenglish.net": "Venezuela",
    "trtworld.com": "Turkey", "aa.com.tr": "Turkey", "aljazeera.com": "Qatar", "aljazeera.net": "Qatar",
    "voanews.com": "United States", "rferl.org": "United States", "rfa.org": "United States",
    "dw.com": "Germany", "france24.com": "France", "rfi.fr": "France", "wam.ae": "UAE",
    "spa.gov.sa": "Saudi Arabia", "arabnews.com": "Saudi Arabia", "belta.by": "Belarus", "prensa-latina.cu": "Cuba",
    "granma.cu": "Cuba", "nhk.or.jp": "Japan", "yna.co.kr": "South Korea", "pna.gov.ph": "Philippines",
    "ddnews.gov.in": "India", "app.com.pk": "Pakistan", "ukrinform.net": "Ukraine", "ukrinform.ua": "Ukraine",
}

# Aggregators / syndicators that republish wire copy word for word; identical headlines on these
# are usually syndication, not coordination.
SYNDICATORS = {"yahoo.com", "msn.com", "aol.com", "newsbreak.com", "ground.news", "inkl.com", "headtopics.com",
               "flipboard.com", "newsnow.co.uk", "dailyhunt.in", "apnews.com", "reuters.com", "afp.com",
               "news.google.com", "upi.com", "einpresswire.com", "prnewswire.com", "globenewswire.com",
               "businesswire.com", "menafn.com", "devdiscourse.com", "big news network.com", "bignewsnetwork.com",
               "latestly.com", "newsr.in", "theprint.in", "socialnews.xyz", "lokmattimes.com", "ptinews.com"}

TLD_COUNTRY = {"uk": "United Kingdom", "ie": "Ireland", "au": "Australia", "nz": "New Zealand", "ca": "Canada",
               "in": "India", "pk": "Pakistan", "bd": "Bangladesh", "lk": "Sri Lanka", "np": "Nepal",
               "ng": "Nigeria", "gh": "Ghana", "ke": "Kenya", "za": "South Africa", "ug": "Uganda", "tz": "Tanzania",
               "zw": "Zimbabwe", "zm": "Zambia", "ph": "Philippines", "my": "Malaysia", "sg": "Singapore",
               "id": "Indonesia", "th": "Thailand", "vn": "Vietnam", "hk": "Hong Kong", "cn": "China", "tw": "Taiwan",
               "jp": "Japan", "kr": "South Korea", "ru": "Russia", "ua": "Ukraine", "by": "Belarus", "pl": "Poland",
               "de": "Germany", "fr": "France", "it": "Italy", "es": "Spain", "pt": "Portugal", "nl": "Netherlands",
               "be": "Belgium", "ch": "Switzerland", "at": "Austria", "se": "Sweden", "no": "Norway", "dk": "Denmark",
               "fi": "Finland", "gr": "Greece", "tr": "Turkey", "il": "Israel", "ae": "UAE", "sa": "Saudi Arabia",
               "qa": "Qatar", "eg": "Egypt", "ir": "Iran", "iq": "Iraq", "jo": "Jordan", "lb": "Lebanon",
               "br": "Brazil", "ar": "Argentina", "mx": "Mexico", "co": "Colombia", "cl": "Chile", "ve": "Venezuela",
               "pe": "Peru", "cu": "Cuba", "jm": "Jamaica", "tt": "Trinidad and Tobago", "mt": "Malta", "cy": "Cyprus",
               "ro": "Romania", "hu": "Hungary", "cz": "Czech Republic", "sk": "Slovakia", "rs": "Serbia",
               "hr": "Croatia", "bg": "Bulgaria", "ge": "Georgia", "am": "Armenia", "az": "Azerbaijan",
               "kz": "Kazakhstan", "af": "Afghanistan", "mm": "Myanmar", "kh": "Cambodia", "fj": "Fiji",
               "na": "Namibia", "bw": "Botswana", "mw": "Malawi", "rw": "Rwanda", "et": "Ethiopia", "so": "Somalia",
               "sd": "Sudan", "ly": "Libya", "tn": "Tunisia", "ma": "Morocco", "dz": "Algeria", "kw": "Kuwait",
               "bh": "Bahrain", "om": "Oman", "ye": "Yemen", "sy": "Syria", "ps": "Palestine", "lt": "Lithuania",
               "lv": "Latvia", "ee": "Estonia", "md": "Moldova", "is": "Iceland", "lu": "Luxembourg", "si": "Slovenia",
               "ba": "Bosnia", "mk": "North Macedonia", "al": "Albania", "me": "Montenegro", "us": "United States"}


# ---------------------------------------------------------------- helpers
def log(*a):
    print(*a, file=sys.stderr, flush=True)


def fetch(url, tries=4, timeout=90):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "news-signals/1.0 (personal research)"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            if getattr(e, "code", None) == 404:
                break
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"fetch failed {url}: {last}")


def clean_title(t):
    t = html.unescape(t or "").replace("\n", " ").strip()
    t = re.sub(r"\s+", " ", t)
    # drop trailing " - Outlet Name" / " | Outlet" when it looks like a site name
    for sep in (" | ", " - ", " – ", " — ", " :: "):
        if sep in t:
            head, tail = t.rsplit(sep, 1)
            if len(tail.split()) <= 5 and len(head.split()) >= 4:
                t = head
    return t.strip()


WORD_RE = re.compile(r"[a-z0-9][a-z0-9'’]*")


def words(t):
    return [w.replace("’", "'").strip("'") for w in WORD_RE.findall(t.lower())]


def tokens(t):
    out = []
    for w in words(t):
        if w.endswith("'s"):
            w = w[:-2]
        if len(w) > 2 and w not in STOP and not w.isdigit():
            out.append(w)
    return set(out)


def registered_domain(d):
    d = (d or "").lower().strip()
    if d.startswith("www."):
        d = d[4:]
    return d


def pct_rank(sorted_vals, v):
    if not sorted_vals:
        return 50.0
    return 100.0 * bisect.bisect_left(sorted_vals, v) / len(sorted_vals)


def median(vals):
    s = sorted(vals)
    n = len(s)
    if not n:
        return 0.0
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


# ---------------------------------------------------------------- GKG parsing
def parse_gkg_zip(raw):
    """Yield compact records from one 15-minute GKG 2.1 zip."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        data = z.read(z.namelist()[0]).decode("utf-8", "replace")
    for line in data.split("\n"):
        f = line.split("\t")
        if len(f) < 27 or f[2] != "1":
            continue
        m = TITLE_RE.search(f[26])
        if not m:
            continue
        title = clean_title(m.group(1))
        if len(title) < 20 or len(title.split()) < 4:
            continue
        try:
            ts = int(datetime.strptime(f[1][:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
        tone = (f[15] or "").split(",")
        def tv(i):
            try:
                return round(float(tone[i]), 3)
            except (IndexError, ValueError):
                return 0.0
        quotes = [q for q in (f[22] or "").split("#") if q.strip()]
        # most-mentioned country in the article (FIPS code), i.e. where the story takes place
        locs = Counter()
        for entry in (f[9] or "").split(";"):
            parts = entry.split("#")
            if len(parts) > 2 and len(parts[2]) == 2:
                locs[parts[2]] += 1
        yield {
            "u": f[4], "d": registered_domain(f[3]), "t": title, "ts": ts,
            "tone": tv(0), "pos": tv(1), "neg": tv(2), "pol": tv(3), "sg": tv(5), "wc": int(tv(6)),
            "q": len(quotes), "loc": locs.most_common(1)[0][0] if locs else "",
        }


def gkg_url(dt):
    return f"{BASE}{dt.strftime('%Y%m%d%H%M%S')}.gkg.csv.zip"


def latest_gkg_time():
    txt = fetch(BASE + "lastupdate.txt").decode()
    for line in txt.splitlines():
        if line.strip().endswith(".gkg.csv.zip"):
            stamp = line.strip().split("/")[-1][:14]
            return datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    raise RuntimeError("no gkg in lastupdate.txt")


# ---------------------------------------------------------------- state
def load_store(state_dir):
    path = os.path.join(state_dir, "articles.jsonl.gz")
    arts = {}
    if os.path.exists(path):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                try:
                    a = json.loads(line)
                    arts[a["u"]] = a
                except (ValueError, KeyError):
                    pass
    meta = {}
    mp = os.path.join(state_dir, "meta.json")
    if os.path.exists(mp):
        with open(mp) as fh:
            meta = json.load(fh)
    return arts, meta


def save_store(state_dir, arts, meta):
    os.makedirs(state_dir, exist_ok=True)
    with gzip.open(os.path.join(state_dir, "articles.jsonl.gz"), "wt", encoding="utf-8") as fh:
        for a in arts.values():
            fh.write(json.dumps(a, separators=(",", ":")) + "\n")
    with open(os.path.join(state_dir, "meta.json"), "w") as fh:
        json.dump(meta, fh)


def load_domain_countries(state_dir):
    path = os.path.join(state_dir, "domain_country.json")
    if os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    mapping = {}
    try:
        raw = fetch(DOMAIN_COUNTRY_URL, tries=2).decode("utf-8", "replace")
        for line in raw.splitlines():
            parts = [p.strip() for p in line.split("\t")]
            if len(parts) >= 3 and "." in parts[0]:
                mapping[registered_domain(parts[0])] = parts[-1]
        log(f"domain->country map: {len(mapping)} outlets")
    except Exception as e:  # noqa: BLE001
        log("domain country map unavailable:", e)
    if mapping:
        os.makedirs(state_dir, exist_ok=True)
        with open(path, "w") as fh:
            json.dump(mapping, fh)
    return mapping


def country_of(domain, dmap):
    if domain in dmap:
        return dmap[domain]
    parts = domain.split(".")
    for i in range(1, len(parts) - 1):  # try parent domains
        p = ".".join(parts[i:])
        if p in dmap:
            return dmap[p]
    tld = parts[-1] if parts else ""
    if tld in TLD_COUNTRY:
        return TLD_COUNTRY[tld]
    return "Unknown"


# ---------------------------------------------------------------- ingest
def ingest(arts, meta, now):
    try:
        newest = latest_gkg_time()
    except Exception as e:  # noqa: BLE001
        log("could not read lastupdate:", e)
        return 0
    start = newest - timedelta(hours=WINDOW_HOURS + 2)
    if meta.get("last_file"):
        last = datetime.fromtimestamp(meta["last_file"], timezone.utc)
        start = max(start, last + timedelta(minutes=15))
    stamps = []
    t = newest
    while t >= start and len(stamps) < MAX_FILES_PER_RUN:
        stamps.append(t)
        t -= timedelta(minutes=15)
    stamps.reverse()
    log(f"downloading {len(stamps)} GKG files")
    added = 0
    for dt in stamps:
        try:
            raw = fetch(gkg_url(dt))
        except Exception as e:  # noqa: BLE001
            log("skip", dt, e)
            continue
        n = 0
        for rec in parse_gkg_zip(raw):
            if rec["u"] not in arts:
                arts[rec["u"]] = rec
                n += 1
        added += n
        meta["last_file"] = int(dt.timestamp())
        log(f"  {dt:%Y-%m-%d %H:%M} +{n}")
    return added


def update_baseline(state_dir, arts):
    """Daily document counts per title token, kept for 8 days (for the 'sudden spike' sign)."""
    path = os.path.join(state_dir, "baseline.json")
    base = {}
    if os.path.exists(path):
        with open(path) as fh:
            base = json.load(fh)
    by_day = defaultdict(Counter)
    days_seen = defaultdict(set)
    for a in arts.values():
        day = datetime.fromtimestamp(a["ts"], timezone.utc).strftime("%Y-%m-%d")
        by_day[day].update(tokens(a["t"]))
        days_seen[day].add(datetime.fromtimestamp(a["ts"], timezone.utc).hour)
    for day, c in by_day.items():
        hrs = len(days_seen[day])
        if hrs >= base.get(day, {}).get("_hours", 0):   # never replace a fuller day with a pruned one
            entry = dict(c.most_common(40000))
            entry["_hours"] = hrs
            base[day] = entry
    keep = sorted(base)[-8:]
    base = {d: base[d] for d in keep}
    with open(path, "w") as fh:
        json.dump(base, fh)
    return base


# ---------------------------------------------------------------- clustering
class DSU:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def cluster(docs):
    toks = [tokens(d["t"]) for d in docs]
    df = Counter()
    for ts in toks:
        df.update(ts)
    n = len(docs)
    dsu = DSU(n)
    buckets = defaultdict(list)
    for i, ts in enumerate(toks):
        useful = sorted((w for w in ts if df[w] >= 2), key=lambda w: (df[w], w))[:5]
        for x in range(len(useful)):
            for y in range(x + 1, len(useful)):
                buckets[(useful[x], useful[y])].append(i)
    for members in buckets.values():
        if len(members) < 2:
            continue
        seed = members[0]
        prev = seed
        for j in members[1:]:
            if jaccard(toks[j], toks[seed]) >= 0.25 or jaccard(toks[j], toks[prev]) >= 0.34:
                dsu.union(seed, j)
            prev = j
    groups = defaultdict(list)
    for i in range(n):
        groups[dsu.find(i)].append(i)
    # cohesion pass: chained unions can drift; drop members unlike the group's core words
    out = []
    for g in groups.values():
        if len(g) < 4:
            out.append(g)
            continue
        tc = Counter(w for i in g for w in toks[i])
        core = {w for w, c in tc.items() if c >= max(2, 0.35 * len(g))} or {w for w, _ in tc.most_common(4)}
        keep = [i for i in g if len(toks[i] & core) / max(1, min(len(core), len(toks[i]))) >= 0.4]
        if len(keep) >= 2:
            out.append(keep)
    return out, toks, df


# ---------------------------------------------------------------- grading
def level(score):
    return "high" if score >= 60 else ("medium" if score >= 35 else "low")


def phrase_shingles(title, k=5):
    w = words(title)
    return {" ".join(w[i:i + k]) for i in range(len(w) - k + 1)}


def contains_any_phrase(t, phrases):
    lt = t.lower()
    return any(p in lt for p in phrases)


def grade_story(members, docs, toks, df, ctx):
    arts = [docs[i] for i in members]
    titles = [a["t"] for a in arts]
    domains = sorted({a["d"] for a in arts})
    nd = len(domains)
    dom_country = {d: country_of(d, ctx["dmap"]) for d in domains}

    # ---- 1. emotion before facts
    neg = median([a["neg"] for a in arts])
    pol = median([a["pol"] for a in arts])
    emo_hits = Counter()
    emo_titles = 0
    for t in titles:
        hit = [w for w in words(t) if w in EMOTION_WORDS]
        if hit:
            emo_titles += 1
            emo_hits.update(hit)
    emo_rate = emo_titles / len(titles)
    s1 = 0.45 * pct_rank(ctx["neg_sorted"], neg) + 0.25 * pct_rank(ctx["pol_sorted"], pol) + 0.30 * min(100, emo_rate * 250)
    r1 = (f"Article language is more negative than {pct_rank(ctx['neg_sorted'], neg):.0f}% of today's coverage")
    if emo_hits and emo_rate >= 0.05:
        r1 += f"; {emo_rate*100:.0f}% of headlines use charged words like " + ", ".join(f"“{w}”" for w, _ in emo_hits.most_common(3))
    r1 += "."

    # ---- 2. same phrase everywhere
    sh_domains = defaultdict(set)
    for a in arts:
        if a["d"] in SYNDICATORS:
            continue
        for s in phrase_shingles(a["t"]):
            sh_domains[s].add(a["d"])
    best, best_d, best_c = None, set(), set()
    for s, ds in sh_domains.items():
        if len(ds) < 3:
            continue
        sw = s.split()
        if sum(1 for w in sw if w not in STOP) < 2:
            continue
        cs = {dom_country[d] for d in ds if dom_country.get(d, "Unknown") != "Unknown"}
        key = (len(cs), len(ds))
        if best is None or key > (len(best_c), len(best_d)):
            best, best_d, best_c = s, ds, cs
    non_syn = max(1, len([d for d in domains if d not in SYNDICATORS]))
    if best:
        share = len(best_d) / non_syn
        s2 = min(100, 100 * share * min(1, len(best_c) / 3) * min(1, len(best_d) / 5) * 1.4)
        r2 = (f"The wording “{best}” appears in {len(best_d)} different outlets"
              f" across {max(1, len(best_c))} {'country' if len(best_c) <= 1 else 'countries'}.")
        if len(best_c) <= 1:
            r2 += " All in one country, so shared wire copy is a likely explanation."
    else:
        s2 = 0.0
        r2 = "No identical phrasing repeated across 3+ independent outlets."

    # ---- 3. sourcing loops back on itself
    noquote = sum(1 for a in arts if a["q"] == 0) / len(arts)
    attrib = sum(1 for t in titles if (set(words(t)) & ATTRIBUTION_WORDS) or contains_any_phrase(t, ATTRIBUTION_PHRASES)) / len(titles)
    state_domains = [d for d in domains if d in STATE_MEDIA]
    state_share = len(state_domains) / nd
    s3 = 0.45 * pct_rank(ctx["noquote_rates"], noquote) + 0.35 * min(100, attrib * 300) + 0.20 * min(100, state_share * 400)
    typical = median(ctx["noquote_rates"])
    bits = [f"{noquote*100:.0f}% of articles quote no one directly (typical story today: {typical*100:.0f}%)"]
    if attrib >= 0.05:
        bits.append(f"{attrib*100:.0f}% of headlines lean on “reportedly / sources / claims”")
    if state_domains:
        bits.append("state-affiliated outlets carrying it: " + ", ".join(
            f"{d} ({STATE_MEDIA[d]})" for d in state_domains[:4]))
    r3 = "; ".join(bits) + "."

    # ---- 4. timing: sudden spike
    first = min(a["ts"] for a in arts)
    now = ctx["now"]
    hours = [0] * WINDOW_HOURS
    for a in arts:
        h = int((now - a["ts"]) // 3600)
        if 0 <= h < WINDOW_HOURS:
            hours[WINDOW_HOURS - 1 - h] += 1
    peak = max(hours)
    # baseline: how common were this story's most distinctive words on previous days?
    cf = Counter(w for i in members for w in toks[i])
    N = ctx["n_docs"]
    distinctive = [w for w, _ in sorted(cf.items(), key=lambda kv: -(kv[1] * math.log(N / df[kv[0]] + 1)))
                   if cf[w] >= max(2, len(members) * 0.3)][:3] or [w for w, _ in cf.most_common(3)]
    prior_days = ctx["prior_days"]
    spike_ratio = None
    if prior_days and distinctive:
        today = min(df[w] for w in distinctive[:2])
        prior = [min(day.get(w, 0) for w in distinctive[:2]) for day in prior_days]
        avg_prior = sum(prior) / len(prior)
        spike_ratio = (today + 3) / (avg_prior + 3)
    if spike_ratio is not None:
        s4 = min(100, 30 * math.log2(spike_ratio)) if spike_ratio > 1 else 0
        r4 = (f"Its key terms ({', '.join(distinctive[:2])}) show up about {spike_ratio:.0f}× more than on recent days"
              if spike_ratio >= 2 else f"Its key terms ({', '.join(distinctive[:2])}) were already in the news on recent days")
        r4 += f"; the busiest hour carried {peak} of {len(arts)} articles."
    else:
        s4 = None
        r4 = "Not graded yet: the tracker needs about 3 days of history to know what's normal."

    # ---- 5. us vs them / pressure
    sg = median([a["sg"] for a in arts])
    ut_hits = Counter()
    ut_titles = 0
    for t in titles:
        hit = [w for w in words(t) if w in USTHEM_WORDS]
        urg = contains_any_phrase(t, URGENCY_PHRASES)
        if hit or urg:
            ut_titles += 1
            ut_hits.update(hit or ["urgency"])
    ut_rate = ut_titles / len(titles)
    s5 = 0.55 * pct_rank(ctx["sg_sorted"], sg) + 0.45 * min(100, ut_rate * 300)
    r5 = f"Use of “we / they” group language is higher than {pct_rank(ctx['sg_sorted'], sg):.0f}% of today's coverage"
    if ut_hits and ut_rate >= 0.05:
        r5 += f"; {ut_rate*100:.0f}% of headlines use words like " + ", ".join(f"“{w}”" for w, _ in ut_hits.most_common(3))
    r5 += "."

    signs = [
        {"key": "emotion", "score": round(s1), "level": level(s1), "why": r1},
        {"key": "phrase", "score": round(s2), "level": level(s2), "why": r2},
        {"key": "sourcing", "score": round(s3), "level": level(s3), "why": r3},
        {"key": "timing", "score": None if s4 is None else round(s4),
         "level": "pending" if s4 is None else level(s4), "why": r4},
        {"key": "usthem", "score": round(s5), "level": level(s5), "why": r5},
    ]
    graded = [s["score"] for s in signs if s["score"] is not None]
    overall = round(sum(graded) / len(graded))

    # ---- countries: where is it pushed hardest relative to normal?
    cc = Counter(dom_country[a["d"]] for a in arts)
    countries = []
    for c, k in cc.most_common():
        base_share = ctx["country_share"].get(c, 0.0001)
        lift = (k / len(arts)) / base_share
        countries.append({"c": c, "n": k, "lift": round(lift, 1)})
    pushed = [c for c in countries if c["c"] != "Unknown" and c["n"] >= 3 and c["lift"] >= 2][:3]

    # ---- representative headline: the one sharing most words with the rest
    tc = Counter(w for i in members for w in toks[i])
    rep = max(members, key=lambda i: (sum(tc[w] for w in toks[i]) / (len(toks[i]) ** 0.5 + 1), -len(docs[i]["t"])))

    # ---- sample articles, one per outlet, newest first
    seen, sample = set(), []
    for a in sorted(arts, key=lambda a: -a["ts"]):
        if a["d"] in seen:
            continue
        seen.add(a["d"])
        sample.append({"t": a["t"], "u": a["u"], "d": a["d"], "c": dom_country[a["d"]], "ts": a["ts"],
                       "state": STATE_MEDIA.get(a["d"])})
        if len(sample) >= 15:
            break

    # ---- scope: is this a U.S. story or a world story? Decided by where it takes place.
    locs = Counter(a.get("loc") for a in arts if a.get("loc"))
    if locs and sum(locs.values()) >= 0.3 * len(arts):
        scope = "us" if locs.most_common(1)[0][0] == "US" else "world"
    else:  # older records without place data: fall back to where the outlets are
        us_share = sum(1 for d in domains if dom_country[d] == "United States") / nd
        scope = "us" if us_share >= 0.6 else "world"

    last3 = now - 3 * 3600
    d3 = len({a["d"] for a in arts if a["ts"] >= last3})
    day_dom = defaultdict(set)
    for a in arts:
        day_dom[datetime.fromtimestamp(a["ts"], timezone.utc).strftime("%Y-%m-%d")].add(a["d"])
    return {
        "_sig": [w for w, _ in cf.most_common(20)], "_domains": domains,
        "_days": {d: len(v) for d, v in day_dom.items()},
        "title": docs[rep]["t"], "scope": scope,
        "terms": distinctive,
        "articles": len(arts), "outlets": nd, "outlets_3h": d3,
        "first": first, "last": max(a["ts"] for a in arts),
        "hours": hours,
        "countries": countries[:12], "pushed_in": pushed,
        "state_outlets": [{"d": d, "c": STATE_MEDIA[d]} for d in state_domains],
        "signs": signs, "overall": overall, "lit": sum(1 for s in signs if (s["score"] or 0) >= 60),
        "sample": sample,
        "spike": round(spike_ratio, 1) if spike_ratio else None,
    }


# ---------------------------------------------------------------- main build
def build(arts, baseline, dmap, now):
    cutoff = now - WINDOW_HOURS * 3600
    docs = [a for a in arts.values() if a["ts"] >= cutoff]
    docs.sort(key=lambda a: a["ts"])
    log(f"clustering {len(docs)} articles from the last {WINDOW_HOURS}h")
    groups, toks, df = cluster(docs)

    today = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    yesterday = datetime.fromtimestamp(now - 86400, timezone.utc).strftime("%Y-%m-%d")
    prior_days = [v for k, v in sorted(baseline.items()) if k not in (today, yesterday)][-6:]

    # global context for percentiles
    all_country = Counter(country_of(a["d"], dmap) for a in docs)
    total = max(1, len(docs))
    ctx = {
        "now": now, "dmap": dmap, "prior_days": prior_days, "n_docs": total,
        "neg_sorted": sorted(a["neg"] for a in docs),
        "pol_sorted": sorted(a["pol"] for a in docs),
        "sg_sorted": sorted(a["sg"] for a in docs),
        "country_share": {c: k / total for c, k in all_country.items()},
    }
    # per-story "no quote" rates for comparison: computed over all multi-outlet groups
    big = [g for g in groups if len({docs[i]["d"] for i in g}) >= MIN_DOMAINS]
    ctx["noquote_rates"] = sorted(sum(1 for i in g if docs[i]["q"] == 0) / len(g) for g in big) or [0.5]

    stories = []
    for g in big:
        s = grade_story(g, docs, toks, df, ctx)
        stories.append(s)
    log(f"{len(stories)} stories with {MIN_DOMAINS}+ outlets")

    for i, s in enumerate(sorted(stories, key=lambda s: -s["outlets"])):
        s["id"] = f"s{i}"
    def hot_score(s):
        spike = min(s["spike"] or 1, 8)
        return (s["outlets_3h"] + 0.15 * s["outlets"]) * (1 + spike / 8)
    lists, keep = {}, {}
    for scope in ("all", "us", "world"):
        pool = stories if scope == "all" else [s for s in stories if s["scope"] == scope]
        hot = sorted(pool, key=lambda s: -hot_score(s))[:60]
        covered = sorted(pool, key=lambda s: -s["outlets"])[:60]
        latest = sorted([s for s in pool if s["first"] >= now - 6 * 3600 and s["outlets"] >= 5],
                        key=lambda s: -s["first"])[:60]
        lists[scope] = {"hot": [s["id"] for s in hot], "covered": [s["id"] for s in covered],
                        "latest": [s["id"] for s in latest]}
        for s in hot + covered + latest:
            keep[s["id"]] = s
    return {
        "generated": now,
        "window_hours": WINDOW_HOURS,
        "articles": len(docs),
        "outlets": len({a["d"] for a in docs}),
        "countries": len([c for c in all_country if c != "Unknown"]),
        "stories_total": len(stories),
        "baseline_days": len(prior_days),
        "lists": lists,
        "stories": {k: public(v) for k, v in keep.items()},
        "_all": stories,
    }


def public(s):
    return {k: v for k, v in s.items() if not k.startswith("_")}


# ---------------------------------------------------------------- 3-week archive
ARCHIVE_DAYS = 21
ARCHIVE_MIN_OUTLETS = 5


def update_archive(state_dir, stories, now):
    """Merge this run's 24h stories into a rolling archive of story summaries.
    Each run sees a full 24h window, so gaps between runs shorter than a day lose nothing."""
    path = os.path.join(state_dir, "archive.json.gz")
    arch = []
    if os.path.exists(path):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            arch = json.load(fh)
    active = [a for a in arch if a["last"] >= now - 72 * 3600]
    nxt = max([int(a["aid"][1:]) for a in arch] + [0]) + 1
    for s in stories:
        if s["outlets"] < ARCHIVE_MIN_OUTLETS:
            continue
        sig = set(s["_sig"])
        best, best_j = None, 0.0
        for a in active:
            j = jaccard(sig, set(a["sig"]))
            if j > best_j:
                best, best_j = a, j
        if best is None or best_j < 0.3:
            best = {"aid": f"a{nxt}", "first": s["first"], "last": s["last"], "sig": s["_sig"],
                    "dom": [], "n_out": 0, "days": {}, "peak": 0, "snap": None}
            nxt += 1
            arch.append(best)
            active.append(best)
        best["first"] = min(best["first"], s["first"])
        best["last"] = max(best["last"], s["last"])
        merged_sig = Counter(best["sig"]) + Counter(s["_sig"])
        best["sig"] = [w for w, _ in merged_sig.most_common(25)]
        doms = set(best["dom"]) | set(s["_domains"])
        best["n_out"] = max(best["n_out"], len(doms))
        best["dom"] = sorted(doms)[:4000]
        for d, n in s["_days"].items():
            best["days"][d] = max(best["days"].get(d, 0), n)
        if s["outlets"] >= best["peak"]:      # keep the snapshot from the story's biggest day
            best["peak"] = s["outlets"]
            best["snap"] = public(s)
        else:                                  # still refresh how many signs are lit if it got worse
            if s["lit"] > best["snap"]["lit"]:
                best["snap"]["signs"], best["snap"]["lit"], best["snap"]["overall"] = s["signs"], s["lit"], s["overall"]
    arch = [a for a in arch if a["last"] >= now - ARCHIVE_DAYS * 86400]
    for a in arch:                            # drop outlet lists once a story goes quiet
        if a["last"] < now - 72 * 3600:
            a["dom"] = []
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        json.dump(arch, fh, separators=(",", ":"))
    return arch


def history_feed(arch, now):
    """Lists for the 7-day and 3-week views, in the same shape the page already reads."""
    today = datetime.fromtimestamp(now, timezone.utc).date()
    out = {"generated": now, "windows": {}, "stories": {}}
    for days in (7, ARCHIVE_DAYS):
        start = now - days * 86400
        pool = []
        for a in arch:
            if a["last"] < start or not a["snap"]:
                continue
            s = dict(a["snap"])
            s["id"] = a["aid"]
            s["outlets"] = a["n_out"]
            s["first"], s["last"] = a["first"], a["last"]
            s["articles"] = s.get("articles", 0)
            s["sample"] = s.get("sample", [])[:8]
            bins = []
            for k in range(days - 1, -1, -1):
                d = (today - timedelta(days=k)).strftime("%Y-%m-%d")
                bins.append(a["days"].get(d, 0))
            s["days_" + str(days)] = bins
            s["recent"] = sum(bins[-2:])
            pool.append(s)
        lists = {}
        for scope in ("all", "us", "world"):
            p = pool if scope == "all" else [s for s in pool if s.get("scope") == scope]
            hot = sorted(p, key=lambda s: -(s["recent"] + 0.1 * s["outlets"]))[:80]
            covered = sorted(p, key=lambda s: -s["outlets"])[:80]
            latest = sorted([s for s in p if s["outlets"] >= 10], key=lambda s: -s["first"])[:80]
            lists[scope] = {"hot": [s["id"] for s in hot], "covered": [s["id"] for s in covered],
                            "latest": [s["id"] for s in latest]}
            for s in hot + covered + latest:
                prev = out["stories"].get(s["id"], {})
                prev.update(s)
                prev.pop("recent", None)
                out["stories"][s["id"]] = prev
        out["windows"][str(days)] = lists
    oldest = min((a["first"] for a in arch), default=now)
    out["history_days"] = round((now - oldest) / 86400, 1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sample", help="jsonl of pre-parsed records (offline test)")
    ap.add_argument("--now", type=int, help="override current time (epoch seconds)")
    args = ap.parse_args()

    now = args.now or int(time.time())
    arts, meta = load_store(args.state)
    if args.sample:
        with open(args.sample) as fh:
            for line in fh:
                a = json.loads(line)
                arts[a["u"]] = a
        dmap = {}
    else:
        ingest(arts, meta, now)
        dmap = load_domain_countries(args.state)
    cutoff = now - STORE_HOURS * 3600
    arts = {u: a for u, a in arts.items() if a["ts"] >= cutoff}
    save_store(args.state, arts, meta)
    baseline = update_baseline(args.state, arts)

    feed = build(arts, baseline, dmap, now)
    arch = update_archive(args.state, feed.pop("_all"), now)
    hist = history_feed(arch, now)
    feed["history_days"] = hist["history_days"]
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "feed.json"), "w") as fh:
        json.dump(feed, fh, separators=(",", ":"))
    with open(os.path.join(args.out, "history.json"), "w") as fh:
        json.dump(hist, fh, separators=(",", ":"))
    log(f"archive: {len(arch)} stories over {hist['history_days']} days")
    log(f"wrote feed.json: {len(feed['stories'])} stories, {feed['articles']} articles")


if __name__ == "__main__":
    main()
