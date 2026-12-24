#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gece Ajanı: Din Eğitimi ve ilişkili alanlarda akademik literatür taraması."""

import os, re, json, time, html, ssl, smtplib
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

CONTACT_EMAIL = os.environ.get("GMAIL_ADDRESS", "").strip() or "academic.research.bot@gmail.com"
USER_AGENT = f"GeceAjani/2.0 (mailto:{CONTACT_EMAIL})"
GEMINI_DEFAULT_MODEL = "gemini-3.8-flash"
GEMINI_FALLBACK_DEFAULT = "gemini-3.5-flash-lite"
REQUEST_RETRIES = 3
MAX_RESULTS_PER_QUERY = 15
GEMINI_BATCH_SIZE = 5

RESEARCH_CATEGORIES = [
    "Din Eğitimi",
    "Din Eğitimi Felsefesi ve Metodolojisi",
    "Eğitim Felsefesi",
    "Ahlak ve Değerler Eğitimi",
    "Dinî Gelişim ve Tecrübe",
    "Estetik, Sanat ve Eğitim",
]

SEARCH_QUERIES = [
    "din eğitimi bilimi", "din eğitimi", "din öğretimi", "dinî öğrenme",
    "dini öğrenme", "karşılaştırmalı din eğitimi", "din eğitiminin bilimsel temelleri",
    "Religious Education", "Religious Education Studies", "Religious Instruction",
    "Religious Learning", "Comparative Religious Education", "Religionspädagogik",
    "Religionsunterricht", "Religiöses Lernen", "Vergleichende Religionspädagogik",
    "din eğitimi felsefesi", "din eğitimi metodolojisi", "din eğitimi araştırma yöntemleri",
    "Philosophy of Religious Education", "Methodology of Religious Education",
    "Philosophie der Religionspädagogik", "Methodologie der Religionspädagogik",
    "eğitim felsefesi din", "din ve eğitim felsefesi", "ahlak ve eğitim felsefesi",
    "Philosophy of Education religion", "religion and philosophy of education",
    "Bildungsphilosophie Religion", "ahlak eğitimi", "ahlak gelişimi", "değerler eğitimi",
    "karakter eğitimi", "din ve ahlak eğitimi", "Moral Education", "Moral Development",
    "Values Education", "Character Education", "Moralerziehung", "Werteerziehung",
    "Charakterbildung", "dinî gelişim", "dini gelişim", "dinî tecrübe", "dini tecrübe",
    "dinî kimlik", "dinî sosyalleşme", "Religious Development", "Religious Experience",
    "Religious Identity Formation", "Religious Socialization", "Religiöse Entwicklung",
    "Religiöse Erfahrung", "Religiöse Sozialisation", "estetik ve din eğitimi",
    "din sanat ve eğitim", "din eğitiminde sanat", "estetik deneyim ve din eğitimi",
    "Aesthetics and Religious Education", "Art and Religious Education",
    "Ästhetik und Religionspädagogik",
]

SYSTEM_PROMPT = """
Sen Din Eğitimi (Religious Education / Religionspädagogik) alanında uzman,
son derece seçici ve titiz bir akademik hakemsin. Yalnızca Din Eğitimi ve
DOĞRUDAN ilişkili çalışmaları kabul et.

KABUL EDİLEBİLİR ALTI KATEGORİ:
1. Din Eğitimi: Din eğitimi bilimi, din öğretimi, dinî öğrenme, karşılaştırmalı
   din eğitimi, okulda din dersleri, din öğretim programları ve materyalleri.
2. Din Eğitimi Felsefesi ve Metodolojisi: Din eğitiminin epistemolojik,
   ontolojik, hermenötik temelleri; metodolojisi ve araştırma yöntemleri.
3. Eğitim Felsefesi: Yalnızca din, inanç, ahlak veya maneviyat boyutuyla
   doğrudan bağlantılı eğitim felsefesi ve eğitim düşüncesi tarihi.
4. Ahlak ve Değerler Eğitimi: Ahlak eğitimi/gelişimi, değerler, karakter
   eğitimi ve din-ahlak ilişkisi bağlamındaki eğitimsel süreçler.
5. Dinî Gelişim ve Tecrübe: Dinî gelişim, tecrübe, kimlik oluşumu ve
   sosyalleşme; eğitimsel, pedagojik veya gelişimsel bağlamda.
6. Estetik, Sanat ve Eğitim: Din eğitiminde sanat, estetik deneyim ve
   din-sanat-eğitim ilişkisi.

KESİNLİKLE ELE: Eğitim boyutu bulunmayan saf kelam, hadis, fıkıh, tefsir
ve teoloji; genel dinler/mezhepler tarihi, siyasi tarih, etnik kimlik,
genel din sosyolojisi; din/ahlak/maneviyatla bağlantısı olmayan genel eğitim.
Yalnızca başlık benzerliği yeterli değildir. Özet yoksa veya eğitimsel bağ
belirsizse ELE. İçerikte olmayan bulgu, amaç veya yöntem uydurma.

Yalnızca aşağıdaki JSON biçiminde yanıt ver; Markdown kod bloğu kullanma:
{"results":[{"id":0,"is_relevant":true,"category":"Din Eğitimi",
"tr_explanation":"Kayda dayalı Türkçe açıklama.","importance":"Literatür açısından gerekçeli önemi."}]}
"""


def turkey_now():
    return datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=3)))


def http_json(url, headers=None, data=None, timeout=60):
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        h.update(headers)
    req = Request(url, headers=h, data=data)
    for attempt in range(REQUEST_RETRIES + 1):
        try:
            with urlopen(req, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8", errors="replace"))
        except HTTPError as e:
            message = f"HTTP {e.code}: {e.reason}"
            if e.code in (429, 500, 502, 503, 504) and attempt < REQUEST_RETRIES:
                time.sleep(4 * (attempt + 1)); continue
            return {"_error": message}
        except URLError as e:
            if attempt < REQUEST_RETRIES:
                time.sleep(3 * (attempt + 1)); continue
            return {"_error": f"Bağlantı hatası: {e.reason}"}
        except Exception as e:
            return {"_error": str(e)}
    return {"_error": "Maksimum tekrar sayısına ulaşıldı."}


def norm_title(value):
    value = re.sub(r"[^\w\s]", " ", str(value or "").lower(), flags=re.UNICODE)
    return " ".join(value.split())


def clean_doi(value):
    value = str(value or "").strip()
    value = re.sub(r"^https?://(dx\.)?doi\.org/", "", value, flags=re.I)
    return value.lower().rstrip(".,;)]}")


def previous_records():
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    dois, titles = set(), set()
    if not token or not repo:
        print("[Bilgi] GitHub arşivi için token/repository bulunamadı.")
        return dois, titles
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    page = 1
    while True:
        data = http_json(f"https://api.github.com/repos/{repo}/issues?state=all&per_page=100&page={page}", headers)
        if not isinstance(data, list):
            print("[Uyarı] GitHub arşivi okunamadı:", data.get("_error")); break
        if not data: break
        for issue in data:
            if "pull_request" in issue: continue
            body = issue.get("body") or ""
            for d in re.findall(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", body, re.I):
                if clean_doi(d): dois.add(clean_doi(d))
            for t in re.findall(r"\*\*(.*?)\*\*", body):
                if len(norm_title(t)) > 12: titles.add(norm_title(t))
        if len(data) < 100: break
        page += 1; time.sleep(0.4)
    print(f"[Arşiv] {len(dois)} DOI, {len(titles)} başlık bulundu.")
    return dois, titles


def openalex_abstract(index):
    if not isinstance(index, dict): return ""
    words = []
    for word, positions in index.items():
        for pos in positions: words.append((pos, word))
    words.sort(key=lambda x: x[0])
    return " ".join(w for _, w in words)


def search_openalex(start, end):
    found = []
    date_filter = f"from_publication_date:{start:%Y-%m-%d},to_publication_date:{end:%Y-%m-%d}"
    for i, query in enumerate(SEARCH_QUERIES, 1):
        print(f"[OpenAlex {i}/{len(SEARCH_QUERIES)}] {query}")
        url = ("https://api.openalex.org/works?search=" + quote_plus(query) +
               "&filter=" + quote_plus(date_filter) +
               f"&sort=publication_date:desc&per_page={MAX_RESULTS_PER_QUERY}" +
               "&mailto=" + quote_plus(CONTACT_EMAIL))
        data = http_json(url); time.sleep(0.6)
        if not isinstance(data, dict) or data.get("_error"):
            print("  [Uyarı]", data.get("_error", "Yanıt okunamadı")); continue
        for w in data.get("results") or []:
            title = w.get("title")
            if not title: continue
            authors = [a.get("author", {}).get("display_name") for a in w.get("authorships", [])
                       if a.get("author", {}).get("display_name")]
            loc = w.get("primary_location") or {}
            source = loc.get("source") or {}
            doi = clean_doi(w.get("doi"))
            url_value = loc.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else "")
            oa = w.get("open_access") or {}
            found.append({"source_api":"OpenAlex", "matched_query":query, "title":title,
                "year":str(w.get("publication_year") or ""), "authors":", ".join(authors),
                "venue":source.get("display_name") or w.get("publisher") or "",
                "type":w.get("type") or "", "language":w.get("language") or "",
                "abstract":openalex_abstract(w.get("abstract_inverted_index")),
                "doi":doi, "url":url_value, "is_oa":bool(oa.get("is_oa", False))})
    print(f"[OpenAlex] {len(found)} kayıt.")
    return found


def crossref_date(item):
    for key in ("published-print", "published-online", "published", "created"):
        parts = (item.get(key) or {}).get("date-parts") or []
        if parts and parts[0]:
            try: return int(parts[0][0])
            except (ValueError, TypeError): pass
    return None


def search_crossref(start, end):
    found = []
    for i, query in enumerate(SEARCH_QUERIES, 1):
        print(f"[Crossref {i}/{len(SEARCH_QUERIES)}] {query}")
        url = ("https://api.crossref.org/works?query.bibliographic=" + quote_plus(query) +
               f"&filter=from-pub-date:{start:%Y-%m-%d},until-pub-date:{end:%Y-%m-%d}" +
               f"&sort=published&order=desc&rows={MAX_RESULTS_PER_QUERY}" +
               "&mailto=" + quote_plus(CONTACT_EMAIL))
        data = http_json(url); time.sleep(0.6)
        if not isinstance(data, dict) or data.get("_error"):
            print("  [Uyarı]", data.get("_error", "Yanıt okunamadı")); continue
        for item in (data.get("message") or {}).get("items") or []:
            titles = item.get("title") or []
            if not titles: continue
            authors = [f"{a.get('given') or ''} {a.get('family') or ''}".strip()
                       for a in item.get("author") or []]
            authors = [a for a in authors if a]
            container = item.get("container-title") or []
            raw_abstract = re.sub(r"<[^>]*>", " ", item.get("abstract") or "")
            raw_abstract = re.sub(r"\s+", " ", raw_abstract).strip()
            doi = clean_doi(item.get("DOI"))
            found.append({"source_api":"Crossref", "matched_query":query, "title":titles[0],
                "year":str(crossref_date(item) or ""), "authors":", ".join(authors),
                "venue":container[0] if container else item.get("publisher", ""),
                "type":item.get("type") or "", "language":item.get("language") or "",
                "abstract":raw_abstract, "doi":doi,
                "url":item.get("URL") or (f"https://doi.org/{doi}" if doi else ""), "is_oa":None})
    print(f"[Crossref] {len(found)} kayıt.")
    return found


def unique_records(raw, seen_dois, seen_titles, start, end):
    unique, uncertain = [], []
    run_dois, run_titles = set(), set()
    for record in raw:
        doi = clean_doi(record.get("doi")); title = norm_title(record.get("title"))
        if doi and (doi in seen_dois or doi in run_dois): continue
        if title and (title in seen_titles or title in run_titles): continue
        if doi: run_dois.add(doi)
        if title: run_titles.add(title)
        match = re.search(r"\b(19|20)\d{2}\b", str(record.get("year") or ""))
        if not match:
            uncertain.append(record); continue
        year = int(match.group())
        if start.year <= year <= end.year:
            record["doi"] = doi
            unique.append(record)
    return unique, uncertain


def gemini_call(prompt, model, api_key):
    body = json.dumps({"contents":[{"parts":[{"text":prompt}]}],
        "generationConfig":{"responseMimeType":"application/json", "temperature":0.1,
                            "maxOutputTokens":8192}}, ensure_ascii=False).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{quote_plus(model)}:generateContent"
    result = http_json(url, {"x-goog-api-key":api_key, "Content-Type":"application/json"}, body, 90)
    if not isinstance(result, dict) or result.get("_error"):
        raise RuntimeError(result.get("_error", "Gemini yanıtı okunamadı"))
    candidates = result.get("candidates") or []
    if not candidates: raise RuntimeError(f"Gemini aday yanıt üretmedi: {result.get('promptFeedback', {})}")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "\n".join(p.get("text", "") for p in parts if p.get("text"))
    if not text: raise RuntimeError("Gemini yanıtında metin yok.")
    return text


def parse_model_json(raw):
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.I)
    raw = re.sub(r"\s*```$", "", raw)
    first, last = raw.find("{"), raw.rfind("}")
    if first < 0 or last <= first: raise ValueError("JSON nesnesi bulunamadı.")
    return json.loads(raw[first:last+1])


def evaluate_with_gemini(records):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[Hata] GEMINI_API_KEY bulunamadı."); return [], False
    primary = os.environ.get("GEMINI_MODEL", "").strip() or GEMINI_DEFAULT_MODEL
    fallback = os.environ.get("GEMINI_FALLBACK_MODEL", "").strip() or GEMINI_FALLBACK_DEFAULT
    if not records: return [], True
    accepted, successes, failures = [], 0, 0
    for offset in range(0, len(records), GEMINI_BATCH_SIZE):
        batch = records[offset:offset+GEMINI_BATCH_SIZE]
        items = [{"id":i, "title":r.get("title"), "year":r.get("year"),
                  "authors":r.get("authors"), "venue":r.get("venue"),
                  "type":r.get("type"), "language":r.get("language"),
                  "abstract":(r.get("abstract") or "")[:1800]}
                 for i, r in enumerate(batch)]
        prompt = SYSTEM_PROMPT + "\nİNCELE: \n" + json.dumps(items, ensure_ascii=False)
        response = None; last_error = ""
        for model in (primary, fallback):
            try:
                print(f"[Gemini] Paket {offset//GEMINI_BATCH_SIZE+1}: {model}")
                response = gemini_call(prompt, model, api_key); break
            except Exception as e:
                last_error = str(e); print(f"[Gemini hata] {model}: {last_error[:400]}")
        if response is None:
            failures += 1; time.sleep(2); continue
        try:
            parsed = parse_model_json(response)
            for ev in parsed.get("results") or []:
                idx = ev.get("id")
                if not isinstance(idx, int) or idx < 0 or idx >= len(batch): continue
                if ev.get("is_relevant") is not True: continue
                category = str(ev.get("category") or "").strip()
                if category not in RESEARCH_CATEGORIES:
                    print("[Uyarı] Geçersiz kategori; kayıt atlandı:", category); continue
                item = batch[idx].copy()
                item["gemini_category"] = category
                item["tr_explanation"] = str(ev.get("tr_explanation") or "Açıklama üretilemedi.")
                item["importance"] = str(ev.get("importance") or "Önemi mevcut kayıttan belirlenemedi.")
                accepted.append(item)
            successes += 1
        except Exception as e:
            failures += 1; print("[Gemini JSON hatası]", e)
        time.sleep(2)
    print(f"[Gemini] Başarılı paket: {successes}; başarısız: {failures}; uygun kayıt: {len(accepted)}")
    return accepted, successes > 0


def build_report(studies, uncertain, stats, start, end):
    date_text = end.strftime("%d.%m.%Y")
    period = f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"
    groups = {c:[] for c in RESEARCH_CATEGORIES}
    for s in studies:
        if s.get("gemini_category") in groups: groups[s["gemini_category"]].append(s)
    md = ["# Din Eğitimi ve İlişkili Alanlar – Akademik Literatür Bülteni", "",
          f"- **Rapor tarihi:** {date_text}", f"- **Tarama dönemi:** {period}",
          f"- **Ham aday:** {stats['total']}", f"- **Tekil aday:** {stats['unique']}",
          f"- **Uygun bulunan:** {len(studies)}", f"- **Yılı doğrulanamayan:** {len(uncertain)}", "",
          "> Otomatik ön eleme yapılmıştır. Nihai akademik değerlendirme için özgün yayın metni incelenmelidir.", ""]
    h = ["<!doctype html><html lang='tr'><meta charset='utf-8'><style>",
         "body{font:15px Arial;line-height:1.6;color:#263238;max-width:900px;margin:25px auto;padding:0 18px}",
         "h1,h2{color:#17365d}.card{background:#f6f8fa;border-left:4px solid #3977a8;padding:14px;margin:14px 0}",
         ".meta{font-size:13px;color:#46515b}.box{background:white;border:1px solid #ddd;padding:9px;margin-top:8px}",
         "a{overflow-wrap:anywhere}</style><body>", f"<h1>Din Eğitimi Akademik Literatür Bülteni</h1><p>{html.escape(period)}</p>"]
    for cat in RESEARCH_CATEGORIES:
        md += [f"## {cat}", ""]; h.append(f"<h2>{html.escape(cat)}</h2>")
        if not groups[cat]:
            md += ["Bu kategoride uygun yeni çalışma tespit edilmedi.", ""]
            h.append("<p><em>Bu kategoride uygun yeni çalışma tespit edilmedi.</em></p>"); continue
        for s in groups[cat]:
            title = str(s.get("title") or "Başlık yok")
            authors = str(s.get("authors") or "Belirtilmemiş")
            year = str(s.get("year") or "Belirtilmemiş")
            venue = str(s.get("venue") or "Belirtilmemiş")
            typ = str(s.get("type") or "Belirtilmemiş")
            lang = str(s.get("language") or "Belirtilmemiş")
            doi = str(s.get("doi") or "Belirtilmemiş")
            url = str(s.get("url") or "")
            abstract = str(s.get("abstract") or "Özgün özet kayıtta bulunamadı.")
            explanation = str(s.get("tr_explanation") or "")
            importance = str(s.get("importance") or "")
            oa = "OpenAlex kaydında açık erişim" if s.get("is_oa") is True else "Açık erişim doğrulanmadı"
            md += [f"### {title}", f"- **Yazar(lar):** {authors}", f"- **Yıl:** {year}",
                   f"- **Dergi/yayın:** {venue}", f"- **Yayın türü:** {typ}", f"- **Dil:** {lang}",
                   f"- **DOI:** {doi}", f"- **Erişim:** {oa}", f"- **Bağlantı:** {url or 'Yok'}", "",
                   "**Özgün özet:**", abstract, "", "**Türkçe açıklama:**", explanation, "",
                   "**Din eğitimi açısından önemi:**", importance, "", "---", ""]
            safe_url = html.escape(url, quote=True)
            link = f"<a href='{safe_url}'>{safe_url}</a>" if safe_url else "Bağlantı yok"
            h.append("<div class='card'><h3>"+html.escape(title)+"</h3><div class='meta'>"+
                     f"Yazar: {html.escape(authors)}<br>Yıl: {html.escape(year)}<br>Yayın: {html.escape(venue)}<br>"+
                     f"Tür: {html.escape(typ)}<br>Dil: {html.escape(lang)}<br>DOI: {html.escape(doi)}<br>"+
                     f"Erişim: {html.escape(oa)}<br>Bağlantı: {link}</div>"+
                     f"<div class='box'><b>Özgün özet:</b><br>{html.escape(abstract)}</div>"+
                     f"<div class='box'><b>Türkçe açıklama:</b><br>{html.escape(explanation)}</div>"+
                     f"<div class='box'><b>Din eğitimi açısından önemi:</b><br>{html.escape(importance)}</div></div>")
    if uncertain:
        md += ["## Yayın yılı doğrulanamayan kayıtlar", ""]
        h.append("<h2>Yayın yılı doğrulanamayan kayıtlar</h2><ul>")
        for r in uncertain[:30]:
            t = str(r.get("title") or "Başlık yok")
            md.append(f"- {t} ({r.get('source_api','')})")
            h.append(f"<li>{html.escape(t)} ({html.escape(str(r.get('source_api','')))})</li>")
        h.append("</ul>")
    return "\n".join(md), "\n".join(h) + "</body></html>"


def send_email(subject, text_body, html_body):
    user = os.environ.get("GMAIL_ADDRESS", "").strip()
    password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    if not user or not password:
        print("[Uyarı] Gmail secrets eksik; e-posta gönderilmedi."); return False
    msg = MIMEMultipart("alternative"); msg["Subject"] = subject
    msg["From"] = user; msg["To"] = user
    msg.attach(MIMEText(text_body, "plain", "utf-8")); msg.attach(MIMEText(html_body, "html", "utf-8"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=40) as server:
            server.login(user, password); server.sendmail(user, [user], msg.as_string())
        print("[E-posta] Başarıyla gönderildi."); return True
    except Exception as e:
        print("[E-posta hatası]", e); return False


def create_issue(title, body):
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        print("[Uyarı] GitHub token/repository yok; Issue oluşturulmadı."); return False
    headers = {"Authorization":f"Bearer {token}", "Accept":"application/vnd.github+json",
               "X-GitHub-Api-Version":"2022-11-28", "Content-Type":"application/json"}
    payload = json.dumps({"title":title, "body":body}, ensure_ascii=False).encode("utf-8")
    result = http_json(f"https://api.github.com/repos/{repo}/issues", headers, payload, 40)
    if isinstance(result, dict) and result.get("html_url"):
        print("[GitHub] Issue oluşturuldu:", result["html_url"]); return True
    print("[GitHub Issue hatası]", result.get("_error", result)); return False


def main():
    print("=" * 58); print("GECE AJANI ÇALIŞIYOR"); print("=" * 58)
    now = turkey_now()
    try: start = now.replace(year=now.year - 5)
    except ValueError: start = now - timedelta(days=1826)
    print(f"[Tarih] {start:%d.%m.%Y} – {now:%d.%m.%Y}")
    seen_dois, seen_titles = previous_records()
    openalex = search_openalex(start, now)
    crossref = search_crossref(start, now)
    raw = openalex + crossref
    stats = {"openalex":len(openalex), "crossref":len(crossref), "total":len(raw)}
    print(f"[Toplam] {len(raw)} ham kayıt.")
    if not raw:
        raise RuntimeError("OpenAlex ve Crossref üzerinden aday kayıt alınamadı.")
    unique, uncertain = unique_records(raw, seen_dois, seen_titles, start, now)
    stats["unique"] = len(unique)
    print(f"[Tekilleştirme] {len(unique)} aday; {len(uncertain)} belirsiz tarihli kayıt.")
    studies, gemini_ok = evaluate_with_gemini(unique)
    if unique and not gemini_ok:
        raise RuntimeError("Gemini adayları değerlendiremedi. Rapor gönderilmedi.")
    md, html_body = build_report(studies, uncertain, stats, start, now)
    date_text = now.strftime("%d.%m.%Y")
    subject = f"Gece Ajanı | Din Eğitimi Literatür Bülteni – {date_text}"
    issue_title = f"Din Eğitimi Akademik Literatür Raporu – {date_text}"
    email_ok = send_email(subject, md, html_body)
    issue_ok = create_issue(issue_title, md)
    print("=" * 58)
    print("İŞLEM TAMAMLANDI | E-posta:", email_ok, "| GitHub Issue:", issue_ok)
    print("=" * 58)


if __name__ == "__main__":
    main()
