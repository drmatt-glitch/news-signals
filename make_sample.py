#!/usr/bin/env python3
"""Generates fake GKG-like records for testing build.py offline. Not real news."""
import json, random, sys, time

random.seed(7)
now = int(time.time())
OUT = sys.argv[1]

outlets = ["cnn.com", "foxnews.com", "bbc.co.uk", "theguardian.com", "nytimes.com", "rt.com", "tass.com",
           "globaltimes.cn", "cgtn.com", "presstv.ir", "timesofindia.indiatimes.com", "dawn.com", "abc.net.au",
           "cbc.ca", "aljazeera.com", "dw.com", "nzherald.co.nz", "straitstimes.com", "scmp.com", "thehindu.com",
           "news24.com", "punchng.com", "inquirer.net", "jpost.com", "yahoo.com", "independent.ie",
           "kyivindependent.com", "moscowtimes.ru", "arabnews.com", "voanews.com"]

stories = [
    ("Ceasefire talks resume in Geneva as envoys meet for second round", 0.3, 40, 20, False, False),
    ("Western elites betray farmers as regime pushes shocking new grain tax", 0.9, 25, 3, True, True),
    ("Central bank holds rates steady, signals cuts later next year", 0.1, 30, 22, False, False),
    ("Bombshell leak: sources say enemy agents behind chaotic port blackout", 0.85, 18, 2, True, True),
    ("Storm forces evacuations along coast as rivers rise", 0.4, 22, 10, False, False),
    ("Tech giant unveils new chip in race with rivals", 0.05, 15, 12, False, False),
]
dom_country_bias = {1: ["rt.com", "tass.com", "globaltimes.cn", "cgtn.com", "presstv.ir", "moscowtimes.ru"],
                    3: ["rt.com", "tass.com", "presstv.ir", "cgtn.com"]}

recs = []
uid = 0
for si, (title, emo, n, hours_spread, same_phrase, noquote) in enumerate(stories):
    for k in range(n):
        pool = dom_country_bias.get(si, outlets) if random.random() < 0.6 else outlets
        d = random.choice(pool)
        t = title if same_phrase or random.random() < 0.3 else \
            " ".join(w for w in title.split() if random.random() > 0.2) + " " + random.choice(["", "officials", "report", "analysts"])
        ts = now - random.randint(0, hours_spread * 3600)
        uid += 1
        recs.append({"u": f"https://{d}/a/{uid}", "d": d, "t": t.strip(), "ts": ts,
                     "tone": -emo * 8, "pos": 2, "neg": 2 + emo * 8, "pol": 4 + emo * 8,
                     "sg": 0.5 + emo * 3, "wc": 600, "q": 0 if (noquote and random.random() < 0.9) else random.randint(0, 4)})
# noise
words = "local council approves budget for park school road library festival team wins match against rivals".split()
for k in range(600):
    d = random.choice(outlets)
    uid += 1
    recs.append({"u": f"https://{d}/n/{uid}", "d": d, "t": " ".join(random.sample(words, 7)) + f" {k}",
                 "ts": now - random.randint(0, 86400), "tone": random.uniform(-4, 3), "pos": 2, "neg": random.uniform(1, 5),
                 "pol": random.uniform(2, 7), "sg": random.uniform(0, 2), "wc": 400, "q": random.randint(0, 5)})
with open(OUT, "w") as fh:
    for r in recs:
        fh.write(json.dumps(r) + "\n")
print(len(recs), "records")
