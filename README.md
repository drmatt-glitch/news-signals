# News Signals

A personal news tracker. Every hour a GitHub Action downloads the newest English-language web news from
[GDELT](https://www.gdeltproject.org/) (its raw 15-minute Global Knowledge Graph files), groups articles about
the same event into stories, and grades each story on five signs of possible manipulation:

1. **Emotion first:** charged, negative language compared with the rest of today's news
2. **Same phrase:** identical wording across unrelated outlets in several countries
3. **Sourcing loops:** no direct quotes, "reportedly / sources say" headlines, state-affiliated outlets
4. **Sudden spike:** key terms far above their level on previous days (needs ~3 days of history)
5. **Us vs. them:** heavy we/they group language, enemy/traitor framing, urgency cues

The feed is published to GitHub Pages: `https://drmatt-glitch.github.io/news-signals/`

These scores are patterns to look at, not verdicts.

## Files
- `scripts/build.py`: downloads GDELT files, clusters stories, grades them, writes `feed.json`
- `site/index.html`: the feed page (Hot / Most covered / Latest)
- `.github/workflows/update.yml`: runs the build hourly and publishes to the `gh-pages` branch
- `scripts/make_sample.py`: fake data for offline testing only

The rolling 48-hour article store and the daily word baseline live on the `gh-pages` branch under `state/`.
