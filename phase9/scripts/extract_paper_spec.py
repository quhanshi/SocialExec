"""Extract plain-text sections from downloaded Sotopia-ToM arXiv HTML."""
import html
import pathlib
import re

raw = pathlib.Path(r"d:\Work\5\SocialRSI\phase9\data\sotopia_tom_raw\arxiv_2605_02307v2.html").read_text(encoding="utf-8")
urls = sorted(set(re.findall(r"https?://[^\s<>\"')]+", raw)))
print("interesting_urls:", [u for u in urls if any(k in u.lower() for k in ("github", "hugging", "sotopia", "gitlab"))])

txt = re.sub(r"<style.*?</style>|<script.*?</script>", " ", raw, flags=re.S)
txt = re.sub(r"<[^>]+>", " ", txt)
txt = html.unescape(re.sub(r"\s+", " ", txt))
out = pathlib.Path(r"d:\Work\5\SocialRSI\phase9\data\sotopia_tom_raw\arxiv_plain.txt")
out.write_text(txt, encoding="utf-8")
print("plain_len:", len(txt))

for kw in [
    "3 Problem Formulation",
    "3 ",
    "Evaluation Metrics",
    "Disclosure Alignment",
    "Inquiry Alignment",
    "Critical Privacy",
    "Efficiency",
    "InfoMgmt",
    "Interaction Protocol",
    "Broadcast",
    "Direct",
    "Appendix",
]:
    idx = txt.find(kw)
    if idx != -1:
        print(f"\n=== MATCH {kw} (pos={idx}) ===")
        print(txt[max(0, idx - 80) : idx + 1200])
