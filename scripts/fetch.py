#!/usr/bin/env python3
"""Fetch new BSE SME DRHP/RHP documents and save their text into docs/.

Runs inside GitHub Actions. State lives in state.json (URLs already processed).
Output: docs/<YYYY-MM-DD>_<slug>_<type>/*.txt plus index.json (newest first).
"""
import json, os, re, subprocess, sys, time, zipfile, io, datetime, html
import urllib.request

UA = "Mozilla/5.0 (compatible; bse-sme-feed/1.0)"
PAGES = {"DRHP": "https://www.bsesme.com/PublicIssues/SMEIPODRHP.aspx",
         "RHP": "https://www.bsesme.com/PublicIssues/RHP.aspx"}
FIRST_RUN_LIMIT = 5      # on the very first run, only fetch the newest few
MAX_PER_RUN = 8

def get(url, tries=3, timeout=120):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            print("fetch failed", url, e, file=sys.stderr)
            time.sleep(5 * (i + 1))
    raise RuntimeError("could not fetch " + url)

def parse(page_html, kind):
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, re.S | re.I):
        links = re.findall(r"href=['\"]([^'\"]*/download/[^'\"]+)['\"][^>]*>([^<]*)<", tr, re.I)
        if not links:
            continue
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
        if not cells:
            continue
        company = html.unescape(re.sub(r"<[^>]+>", "", cells[0])).strip()
        for href, label in links:
            url = href if href.startswith("http") else "https://www.bsesme.com" + ("" if href.startswith("/") else "/") + href.lstrip("./")
            rows.append({"company": company, "type": kind, "date_label": label.strip(), "url": url.replace(" ", "%20")})
    return rows

def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50]

def to_text(pdf_bytes, out_txt):
    tmp = out_txt + ".pdf"
    open(tmp, "wb").write(pdf_bytes)
    subprocess.run(["pdftotext", "-layout", tmp, out_txt], check=False)
    os.remove(tmp)

def main():
    state = json.load(open("state.json")) if os.path.exists("state.json") else {"seen": []}
    index = json.load(open("index.json")) if os.path.exists("index.json") else []
    seen = set(state["seen"])
    first_run = not state["seen"]
    status = {"run_at_utc": datetime.datetime.utcnow().isoformat(timespec="seconds"), "pages": {}}
    candidates = []
    for kind, url in PAGES.items():
        try:
            rows = parse(get(url).decode("utf-8", "ignore"), kind)
            status["pages"][kind] = "ok (%d rows)" % len(rows)
            candidates += rows
        except Exception as e:
            status["pages"][kind] = "failed: %s" % e
    new = [r for r in candidates if r["url"] not in seen]
    if first_run:
        keep = new[:FIRST_RUN_LIMIT]
        for r in new[FIRST_RUN_LIMIT:]:
            seen.add(r["url"])
        new = keep
    done = 0
    for r in new[:MAX_PER_RUN]:
        try:
            data = get(r["url"], timeout=300)
            m = re.search(r"(\d{2})/(\d{2})/(\d{4})", r["date_label"])
            d = "%s-%s-%s" % (m.group(3), m.group(2), m.group(1)) if m else datetime.date.today().isoformat()
            folder = os.path.join("docs", "%s_%s_%s" % (d, slug(r["company"]), r["type"].lower()))
            os.makedirs(folder, exist_ok=True)
            files = []
            if data[:2] == b"PK":
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for n in z.namelist():
                        if n.lower().endswith(".pdf"):
                            base = slug(os.path.splitext(os.path.basename(n))[0]) or "doc"
                            out = os.path.join(folder, base + ".txt")
                            to_text(z.read(n), out); files.append(out)
            elif data[:4] == b"%PDF":
                out = os.path.join(folder, slug(r["type"]) + ".txt")
                to_text(data, out); files.append(out)
            else:
                raise RuntimeError("unexpected file type")
            index.insert(0, {"company": r["company"], "type": r["type"], "filed": d, "url": r["url"],
                             "folder": folder, "files": files, "fetched_utc": status["run_at_utc"]})
            seen.add(r["url"]); done += 1
        except Exception as e:
            print("document failed", r, e, file=sys.stderr)
            status.setdefault("doc_errors", []).append({"company": r["company"], "url": r["url"], "error": str(e)})
    status["new_documents"] = done
    state["seen"] = sorted(seen)
    json.dump(state, open("state.json", "w"), indent=1)
    json.dump(index, open("index.json", "w"), indent=1, ensure_ascii=False)
    json.dump(status, open("status.json", "w"), indent=1)
    print(json.dumps(status, indent=1))

if __name__ == "__main__":
    main()
