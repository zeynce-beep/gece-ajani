import os, re, json, time, html, smtplib, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

TZ_TR = timezone(timedelta(hours=3))
UA = "AcademicLiteratureAgent/2.0"
source_status, used_models = [], []

def fetch_json(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))

def clean(value):
    value = html.unescape(str(value or ""))
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", value)).strip()

def load_interests():
    with open("ilgi_alanlari.txt", encoding="utf-8") as f:
        return [x.strip() for x in f if x.strip() and not x.lstrip().startswith("#")]

def load_sources():
    result = []
    if not os.path.exists("kaynaklar.txt"):
        return result
    with open("kaynaklar.txt", encoding="utf-8") as f:
        for line in f:
            p = line.strip().split("|", 2)
            if len(p) == 3 and p[0].strip() and not p[0].lstrip().startswith("#"):
                result.append({"type": p[0].strip().upper(), "name": p[1].strip(), "url": p[2].strip()})
    return result

def doi_clean(doi):
    doi = str(doi or "").strip()
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi, flags=re.I)
    return re.sub(r"^doi:\s*", "", doi, flags=re.I).lower()

def make_item(title, authors="", year="", journal="", doi="", url="", abstract="", source="", oa="Bilinmiyor"):
    doi = doi_clean(doi)
    return {"title": clean(title), "authors": clean(authors), "year": str(year or ""),
            "journal": clean(journal), "doi": doi,
            "link": "https://doi.org/" + doi if doi else (url or ""),
            "abstract": clean(abstract), "source": source, "oa": oa}

def openalex_abstract(index):
    if not isinstance(index, dict): return ""
    words = []
    for word, positions in index.items():
        for pos in positions: words.append((pos, word))
    return " ".join(w for _, w in sorted(words))

def search_crossref(query, since, rows=25):
    items = []
    params = {"query.bibliographic": query, "filter": f"from-pub-date:{since}",
              "rows": rows, "select": "DOI,title,author,published,created,container-title,URL,abstract",
              "mailto": os.environ.get("GMAIL_ADDRESS", "")}
    try:
        data = fetch_json("https://api.crossref.org/works?" + urllib.parse.urlencode(params))
        for x in data.get("message", {}).get("items", []):
            titles = x.get("title", [])
            if not titles: continue
            authors = []
            for a in x.get("author", []):
                n = " ".join(v for v in [a.get("given", ""), a.get("family", "")] if v)
                if n: authors.append(n)
            dates = x.get("published", {}).get("date-parts") or x.get("created", {}).get("date-parts") or [[]]
            year = dates[0][0] if dates[0] else ""
            journals = x.get("container-title", [])
            items.append(make_item(titles[0], ", ".join(authors), year,
                journals[0] if journals else "", x.get("DOI"), x.get("URL"),
                x.get("abstract"), "Crossref", "Açık erişim durumu ayrıca doğrulanmadı"))
        source_status.append(f"Crossref / {query}: {len(items)} kayıt")
    except Exception as e: source_status.append(f"Crossref / {query}: Hata: {str(e)[:150]}")
    return items

def search_openalex(query, since, rows=25):
    items = []
    params = {"search": query, "filter": f"from_publication_date:{since}",
              "per-page": rows, "mailto": os.environ.get("GMAIL_ADDRESS", "")}
    try:
        data = fetch_json("https://api.openalex.org/works?" + urllib.parse.urlencode(params))
        for x in data.get("results", []):
            title = x.get("display_name", "")
            if not title: continue
            authors = [a.get("author", {}).get("display_name", "") for a in x.get("authorships", [])]
            loc = x.get("primary_location") or {}
            src = loc.get("source") or {}
            oa = x.get("open_access") or {}
            items.append(make_item(title, ", ".join(a for a in authors if a),
                x.get("publication_year", ""), src.get("display_name", ""),
                x.get("doi", ""), x.get("id", ""),
                openalex_abstract(x.get("abstract_inverted_index")), "OpenAlex",
                "Açık erişim kaydı var" if oa.get("is_oa") else "Açık erişim kaydı bulunamadı"))
        source_status.append(f"OpenAlex / {query}: {len(items)} kayıt")
    except Exception as e: source_status.append(f"OpenAlex / {query}: Hata: {str(e)[:150]}")
    return items

def key(item):
    if item["doi"]: return "doi:" + item["doi"]
    if item["link"]: return "url:" + item["link"].rstrip("/").lower()
    return "title:" + re.sub(r"[^a-z0-9ğüşöçıİ]", "", item["title"].lower())

def previous_keys(repo, token):
    seen = set()
    if not repo or not token: return seen
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": UA}
    for page in range(1, 4):
        url = f"https://api.github.com/repos/{repo}/issues?state=all&per_page=100&page={page}"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as r: issues = json.loads(r.read().decode())
            if not issues: break
            for issue in issues:
                body = issue.get("body") or ""
                for d in re.findall(r"(?:doi\.org/|DOI:\s*)(10\.\d{4,9}/[-._;()/:A-Z0-9]+)", body, re.I):
                    seen.add("doi:" + doi_clean(d))
                for u in re.findall(r"https?://[^\s\)\]>]+", body):
                    seen.add("url:" + u.rstrip("/").lower())
        except Exception as e:
            source_status.append("Önceki raporlar okunamadı: " + str(e)[:120]); break
    return seen

def gemini(prompt, api_key, model):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"temperature": 0.1}}
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as r: data = json.loads(r.read().decode())
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        answer = "".join(p.get("text", "") for p in parts)
        if answer and model not in used_models: used_models.append(model)
        return answer
    except Exception as e:
        source_status.append(f"Gemini {model} hatası: {str(e)[:160]}")
        return ""

def parse_array(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    try:
        value = json.loads(text)
        if isinstance(value, list): return value
    except Exception: pass
    m = re.search(r"\[\s*\{.*\}\s*\]", text, re.S)
    if m:
        try: return json.loads(m.group())
        except Exception: pass
    return []

def relevance_filter(items, interests, api_key, model):
    kept = []
    if not items: return kept
    if not api_key: raise RuntimeError("Gemini anahtarı yok; konu filtresi çalıştırılamadı.")
    for start in range(0, len(items), 10):
        batch = items[start:start+10]
        payload = [{"id": i, "title": x["title"], "abstract": x["abstract"][:1800],
                    "journal": x["journal"], "authors": x["authors"], "year": x["year"]}
                   for i, x in enumerate(batch)]
        prompt = f"""
Sen titiz bir akademik literatür eleme uzmanısın.
Kullanıcının alanları: {json.dumps(interests, ensure_ascii=False)}

Yalnızca şu alanlarla doğrudan ve anlamlı ilişkisi olan çalışmaları kabul et:
din eğitimi bilimi/felsefesi ve metodolojisi; din eğitiminin felsefi-bilimsel temelleri;
epistemoloji/ontoloji/hermeneutik ile din eğitimi; estetik ve eğitim; estetik deneyim
ve ahlak eğitimi; sanat eğitimi; din-sanat-estetik; ahlak/değer/karakter eğitimi;
eğitim felsefesi; dinî tecrübe/gelişim; din öğretimi/öğrenme; karşılaştırmalı din eğitimi.

ÇOK SIKI ELE:
- Başlıkta "din", "tarih", "eğitim", "ahlak", "estetik", "kültür", "kimlik" geçmesi tek başına yeterli değildir.
- Genel tarih, siyaset, sosyoloji, etnik kimlik, kültür tarihi veya dinler tarihi çalışmaları
  bu alanlarla doğrudan pedagojik/eğitsel/felsefi bağ kurmuyorsa ilgisizdir.
- Örnek: "Rusya'da Yahudi Tarihi..." gibi bir çalışma din eğitimiyle açık bağ kurmuyorsa reddedilmelidir.
- Özet yoksa başlıktan kesinlikle anlaşılan ilgili çalışmayı kabul edebilirsin; belirsizse reddet.
- Tam metne erişilememe, konu bakımından ilgili çalışmayı reddetme sebebi değildir.
- Yanlış pozitifleri önlemek için emin olmadığın çalışmayı kabul etme.
Her kayıt için JSON üret. Yalnızca geçerli JSON dizisi döndür:
[{{"id":0,"decision":"relevant","confidence":"high","reason":"...","summary":"Türkçe 2-3 cümlelik açıklama"}}]
decision: relevant / irrelevant / uncertain. confidence: high / medium / low.
Sadece decision relevant ve confidence high/medium ise rapora al.
Kayıtlar: {json.dumps(payload, ensure_ascii=False)}
"""
        response = gemini(prompt, api_key, model)
        results = {x.get("id"): x for x in parse_array(response) if isinstance(x, dict)}
        for i, item in enumerate(batch):
            verdict = results.get(i, {})
            if verdict.get("decision") == "relevant" and verdict.get("confidence") in ("high", "medium"):
                item["reason"] = clean(verdict.get("reason"))
                item["summary"] = clean(verdict.get("summary"))
                kept.append(item)
            else:
                source_status.append(f"Filtre dışı: {item['title'][:100]}")
        time.sleep(2)
    source_status.append(f"İlgililik filtresi: {len(items)} adaydan {len(kept)} kayıt kabul edildi.")
    return kept

def send_email(subject, body):
    user = os.environ.get("GMAIL_ADDRESS")
    password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not user or not password:
        print("Gmail bilgileri eksik; e-posta gönderilmedi."); return
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, user, user
    msg.attach(MIMEText(body, "plain", "utf-8"))
    msg.attach(MIMEText("<html><body>" + html.escape(body).replace("\n", "<br>") +
                        "</body></html>", "html", "utf-8"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
        server.login(user, password)
        server.sendmail(user, [user], msg.as_string())
    print("E-posta gönderildi.")

def create_issue(title, body, repo, token):
    if not repo or not token: return None
    url = f"https://api.github.com/repos/{repo}/issues"
    payload = json.dumps({"title": title, "body": body}).encode()
    req = urllib.request.Request(url, data=payload, method="POST", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "User-Agent": UA, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode()).get("html_url")
    except Exception as e:
        source_status.append("GitHub Issue oluşturulamadı: " + str(e)[:150]); return None

def build_report(items, interests, today, candidates):
    lines = ["# Günlük Akademik Literatür Raporu", f"Tarih: {today}", "",
             f"Yeni aday kayıt: {candidates}", f"İlgili bulunan çalışma: {len(items)}", "",
             "Tarama dilleri: Türkçe, İngilizce ve Almanca", "",
             "Tam metnine erişilemeyen ancak konu bakımından ilgili bulunan çalışmalar da korunmuştur.", "",
             "## Takip edilen alanlar", ""]
    lines += ["- " + x for x in interests]
    lines += ["", "## Konuyla doğrudan ilgili yeni çalışmalar", ""]
    if not items: lines.append("Bu taramada ölçütleri karşılayan yeni çalışma bulunamadı.")
    for n, x in enumerate(items, 1):
        lines += [f"### {n}. {x['title']}", ""]
        for label, value in [("Yazarlar", x["authors"]), ("Yayın yılı", x["year"]),
                             ("Dergi / yayın", x["journal"]), ("DOI", "https://doi.org/"+x["doi"] if x["doi"] else ""),
                             ("Bağlantı", x["link"]), ("Kaynak", x["source"]), ("Erişim", x["oa"])]:
            if value: lines.append(f"**{label}:** {value}")
        lines.append("**İlgililik gerekçesi:** " + (x.get("reason") or "İlgili olarak sınıflandırıldı."))
        if x["abstract"]: lines += ["", "**Orijinal özet:**", x["abstract"][:2400]]
        if x.get("summary"): lines += ["", "**Türkçe akademik değerlendirme:**", x["summary"]]
        elif not x["abstract"]: lines += ["", "Özet/tam metin bulunamadı; bibliyografik kayıt korunmuştur."]
        lines += ["", "---", ""]
    lines += ["## Kaynakların çalışma durumu", ""] + ["- " + x for x in source_status]
    if used_models: lines += ["", "Kullanılan Gemini modeli: " + ", ".join(used_models)]
    return "\n".join(lines)

def main():
    now = datetime.now(TZ_TR)
    today = now.strftime("%d.%m.%Y")
    since = (now - timedelta(days=14)).strftime("%Y-%m-%d")
    repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", "")
    api_key = os.environ.get("GEMINI_API_KEY", "")
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    fallback = os.environ.get("GEMINI_FALLBACK_MODEL", "")
    interests, sources = load_interests(), load_sources()
    if not interests: raise RuntimeError("ilgi_alanlari.txt boş veya bulunamadı.")
    candidates = []
    for term in interests:
        print("Taranıyor:", term)
        candidates += search_openalex(term, since, 25)
        candidates += search_crossref(term, since, 25)
        time.sleep(1)
    for source in sources:
        if source["type"] == "JOURNAL":
            print("Dergi taranıyor:", source["name"])
            candidates += search_crossref(source["name"], since, 35)
            time.sleep(1)
        elif source["type"] in ("API", "CATALOG"):
            source_status.append(f"{source['name']}: Bu sürümde doğrudan API taraması yapılmıyor.")
    unique, keys = [], set()
    for x in candidates:
        k = key(x)
        if k and k not in keys: keys.add(k); unique.append(x)
    seen = previous_keys(repo, token)
    fresh = [x for x in unique if key(x) not in seen][:180]
    print(f"{len(fresh)} yeni aday kayıt; konu uygunluğu değerlendiriliyor.")
    if not api_key: raise RuntimeError("GEMINI_API_KEY eksik; rapor gönderilmedi.")
    # Önce ana model, başarısızsa yedek model.
    probe = gemini('Yalnızca {"ok":true} döndür.', api_key, model)
    if not probe and fallback:
        model = fallback
        probe = gemini('Yalnızca {"ok":true} döndür.', api_key, model)
    if not probe: raise RuntimeError("Gemini yanıt vermedi; e-posta gönderilmedi.")
    accepted = relevance_filter(fresh, interests, api_key, model)
    report = build_report(accepted, interests, today, len(fresh))
    title = f"Akademik Literatür Raporu - {today}"
    issue = create_issue(title, report, repo, token)
    if issue: report += "\n\nGitHub arşiv bağlantısı: " + issue
    send_email(title, report)
    print("Akademik literatür taraması tamamlandı.")

if __name__ == "__main__":
    main()
