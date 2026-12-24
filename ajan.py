#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gece Ajanı: Din Eğitimi akademik literatür tarama sistemi."""
import os, re, json, time, html, ssl, smtplib
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

CONTACT_EMAIL = os.environ.get("GMAIL_ADDRESS", "").strip() or "research-bot@example.com"
USER_AGENT = f"GeceAjani/3.0 (mailto:{CONTACT_EMAIL})"
CATEGORIES = ["Din Eğitimi", "Din Eğitimi Felsefesi ve Metodolojisi", "Eğitim Felsefesi", "Ahlak ve Değerler Eğitimi", "Dinî Gelişim ve Tecrübe", "Estetik, Sanat ve Eğitim"]
SEARCH_QUERIES = [
    "din eğitimi bilimi", "din eğitimi", "din öğretimi", "dinî öğrenme", "dini öğrenme", "karşılaştırmalı din eğitimi", "din eğitiminin bilimsel temelleri", "Religious Education", "Religious Education Studies", "Religious Instruction", "Religious Learning", "Comparative Religious Education", "Religionspädagogik", "Religionsunterricht", "Religiöses Lernen", "Vergleichende Religionspädagogik",
    "din eğitimi felsefesi", "din eğitimi metodolojisi", "din eğitimi araştırma yöntemleri", "Philosophy of Religious Education", "Methodology of Religious Education", "Philosophie der Religionspädagogik", "Methodologie der Religionspädagogik",
    "eğitim felsefesi din", "din ve eğitim felsefesi", "ahlak ve eğitim felsefesi", "Philosophy of Education religion", "religion and philosophy of education", "Bildungsphilosophie Religion",
    "ahlak eğitimi", "ahlak gelişimi", "değerler eğitimi", "karakter eğitimi", "din ve ahlak eğitimi", "Moral Education", "Moral Development", "Values Education", "Character Education", "Moralerziehung", "Werteerziehung", "Charakterbildung",
    "dinî gelişim", "dini gelişim", "dinî tecrübe", "dini tecrübe", "dinî kimlik", "dinî sosyalleşme", "Religious Development", "Religious Experience", "Religious Identity Formation", "Religious Socialization", "Religiöse Entwicklung", "Religiöse Erfahrung", "Religiöse Sozialisation",
    "estetik ve din eğitimi", "din sanat ve eğitim", "din eğitiminde sanat", "estetik deneyim ve din eğitimi", "Aesthetics and Religious Education", "Art and Religious Education", "Ästhetik und Religionspädagogik"
]
MAX_PER_QUERY, BATCH_SIZE, HTTP_TIMEOUT, HTTP_RETRIES = 15, 5, 45, 3


def turkey_now():
    return datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=3)))


def http_json(url, headers=None, data=None, timeout=HTTP_TIMEOUT):
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers: h.update(headers)
    req = Request(url, headers=h, data=data)
    for attempt in range(HTTP_RETRIES + 1):
        try:
            with urlopen(req, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8", errors="replace"))
        except HTTPError as e:
            msg = f"HTTP {e.code}: {e.reason}"
            if e.code in (429, 500, 502, 503, 504) and attempt < HTTP_RETRIES:
                time.sleep(4 * (attempt + 1)); continue
            return {"_error": msg, "_code": e.code}
        except URLError as e:
            if attempt < HTTP_RETRIES:
                time.sleep(3 * (attempt + 1)); continue
            return {"_error": f"Bağlantı hatası: {e.reason}"}
        except Exception as e:
            return {"_error": f"Beklenmeyen hata: {e}"}
    return {"_error": "Tekrar deneme sınırı aşıldı."}


def norm_title(v):
    v = re.sub(r"[^\w\s]", " ", str(v or "").lower(), flags=re.UNICODE)
    return " ".join(v.split())


def norm_doi(v):
    v = re.sub(r"^https?://(dx\.)?doi\.org/", "", str(v or "").strip(), flags=re.I)
    return v.lower().rstrip(".,;)]}")


def year_of(v):
    m = re.search(r"\b(?:19|20)\d{2}\b", str(v or ""))
    return m.group(0) if m else ""


def display(v, fallback="Belirtilmemiş"):
    v = str(v or "").strip()
    return v if v else fallback


# Model ismini sabit yazmak yerine API anahtarının görebildiği modelleri listeler.
def discover_gemini_model(api_key):
    base = "https://generativelanguage.googleapis.com/v1beta/models"
    headers = {"x-goog-api-key": api_key}
    found, token = [], None
    for _ in range(5):
        url = base + ("?pageToken=" + quote_plus(token) if token else "")
        data = http_json(url, headers=headers)
        if not isinstance(data, dict) or "_error" in data:
            err = data.get("_error", "Model listesi okunamadı.") if isinstance(data, dict) else "Geçersiz API yanıtı"
            raise RuntimeError(f"Gemini model listesi alınamadı. API anahtarını/erişimini kontrol edin. Ayrıntı: {err}")
        for m in data.get("models", []):
            if "generateContent" in (m.get("supportedGenerationMethods") or []):
                name = m.get("name", "")
                if name.startswith("models/"): found.append(name.split("/", 1)[1])
        token = data.get("nextPageToken")
        if not token: break
    if not found:
        raise RuntimeError("Bu API anahtarıyla generateContent destekleyen model bulunamadı.")
    preferred = ["gemini-3.8-flash", "gemini-3.8-flash-latest", "gemini-3.1-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.0-flash-lite"]
    for name in preferred:
        if name in found:
            print(f"[Gemini] API tarafından doğrulanan model: {name}")
            return name
    flashes = [x for x in found if "flash" in x.lower() and "embedding" not in x.lower()]
    if flashes:
        flashes.sort(key=lambda x: ("preview" in x.lower(), len(x)))
        print(f"[Gemini] Listelenen Flash modeli: {flashes[0]}")
        return flashes[0]
    geminis = [x for x in found if "gemini" in x.lower()]
    if geminis:
        print(f"[Gemini] Flash yok; kullanılabilir model: {sorted(geminis)[0]}")
        return sorted(geminis)[0]
    raise RuntimeError("API anahtarına açık Gemini metin modeli bulunamadı.")


def call_gemini(api_key, model, prompt):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{quote_plus(model)}:generateContent"
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json", "maxOutputTokens": 8192}}
    response = http_json(url, headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), timeout=90)
    if not isinstance(response, dict) or "_error" in response:
        raise RuntimeError(response.get("_error", "Geçersiz Gemini yanıtı") if isinstance(response, dict) else "Geçersiz Gemini yanıtı")
    candidates = response.get("candidates") or []
    if not candidates: raise RuntimeError("Gemini aday yanıt üretmedi: " + json.dumps(response.get("promptFeedback", {}), ensure_ascii=False))
    parts = (candidates[0].get("content") or {}).get("parts") or []
    texts = [p.get("text", "") for p in parts if p.get("text")]
    if not texts: raise RuntimeError("Gemini yanıtında metin bulunamadı.")
    return "\n".join(texts)


def parse_json(raw):
    s = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a: raise ValueError("Gemini yanıtında JSON nesnesi yok.")
    return json.loads(s[a:b+1])


def fetch_previous():
    token, repo = os.environ.get("GITHUB_TOKEN", "").strip(), os.environ.get("GITHUB_REPOSITORY", "").strip()
    dois, titles = set(), set()
    if not token or not repo:
        print("[Bilgi] GitHub arşiv değişkenleri yok; tekrar kontrolü atlanacak.")
        return dois, titles
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    page = 1
    while True:
        data = http_json(f"https://api.github.com/repos/{repo}/issues?state=all&per_page=100&page={page}", headers=headers)
        if not isinstance(data, list):
            print("[Uyarı] GitHub arşivi okunamadı:", data.get("_error", "Bilinmeyen hata")); break
        if not data: break
        for issue in data:
            if "pull_request" in issue: continue
            body = issue.get("body") or ""
            for doi in re.findall(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", body, flags=re.I):
                if norm_doi(doi): dois.add(norm_doi(doi))
            for title in re.findall(r"^#{2,4}\s+(.+)$", body, flags=re.M):
                if len(norm_title(title)) > 12: titles.add(norm_title(title.strip()))
            for title in re.findall(r"\*\*(.*?)\*\*", body):
                if len(norm_title(title)) > 12: titles.add(norm_title(title))
        if len(data) < 100: break
        page += 1; time.sleep(0.4)
    print(f"[Arşiv] {len(dois)} DOI ve {len(titles)} başlık bulundu.")
    return dois, titles


def abstract_openalex(inv):
    if not isinstance(inv, dict): return ""
    words = []
    for word, positions in inv.items():
        for pos in positions: words.append((pos, word))
    words.sort(key=lambda x: x[0])
    return " ".join(w for _, w in words)


def search_openalex(start, end):
    print("[Tarama] OpenAlex başladı."); out = []
    base = "https://api.openalex.org/works"
    date_filter = f"from_publication_date:{start:%Y-%m-%d},to_publication_date:{end:%Y-%m-%d}"
    for i, q in enumerate(SEARCH_QUERIES, 1):
        print(f"[OpenAlex {i}/{len(SEARCH_QUERIES)}] {q}")
        url = f"{base}?search={quote_plus(q)}&filter={quote_plus(date_filter)}&sort=publication_date:desc&per_page={MAX_PER_QUERY}&mailto={quote_plus(CONTACT_EMAIL)}"
        data = http_json(url); time.sleep(0.7)
        if not isinstance(data, dict) or "_error" in data:
            print("[OpenAlex uyarı]", data.get("_error", "Yanıt alınamadı")); continue
        for w in data.get("results") or []:
            if not w.get("title"): continue
            authors = [a.get("author", {}).get("display_name") for a in (w.get("authorships") or []) if a.get("author", {}).get("display_name")]
            loc = w.get("primary_location") or {}; source = loc.get("source") or {}
            doi = norm_doi(w.get("doi")); oa = w.get("open_access") or {}
            out.append({"source":"OpenAlex", "query":q, "title":str(w["title"]).strip(), "year":str(w.get("publication_year") or ""), "authors":", ".join(authors), "venue":source.get("display_name") or w.get("publisher") or "", "type":w.get("type") or "", "language":w.get("language") or "", "abstract":abstract_openalex(w.get("abstract_inverted_index")), "doi":doi, "url":loc.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else ""), "open_access":oa.get("is_oa")})
    print(f"[OpenAlex] {len(out)} ham kayıt."); return out


def crossref_year(item):
    for key in ("published-print", "published-online", "published", "created"):
        parts = (item.get(key) or {}).get("date-parts") or []
        if parts and parts[0]:
            try: return int(parts[0][0])
            except (ValueError, TypeError): pass
    return None


def search_crossref(start, end):
    print("[Tarama] Crossref başladı."); out = []; base = "https://api.crossref.org/works"
    for i, q in enumerate(SEARCH_QUERIES, 1):
        print(f"[Crossref {i}/{len(SEARCH_QUERIES)}] {q}")
        url = f"{base}?query.bibliographic={quote_plus(q)}&filter=from-pub-date:{start:%Y-%m-%d},until-pub-date:{end:%Y-%m-%d}&sort=published&order=desc&rows={MAX_PER_QUERY}&mailto={quote_plus(CONTACT_EMAIL)}"
        data = http_json(url); time.sleep(0.7)
        if not isinstance(data, dict) or "_error" in data:
            print("[Crossref uyarı]", data.get("_error", "Yanıt alınamadı")); continue
        for item in (data.get("message") or {}).get("items") or []:
            ts = item.get("title") or []
            if not ts: continue
            authors = [f"{a.get('given') or ''} {a.get('family') or ''}".strip() for a in (item.get("author") or [])]
            authors = [a for a in authors if a]
            containers = item.get("container-title") or []; venue = containers[0] if containers else (item.get("publisher") or "")
            abstract = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", item.get("abstract") or "")).strip()
            doi = norm_doi(item.get("DOI"))
            out.append({"source":"Crossref", "query":q, "title":str(ts[0]).strip(), "year":str(crossref_year(item) or ""), "authors":", ".join(authors), "venue":venue, "type":item.get("type") or "", "language":item.get("language") or "", "abstract":abstract, "doi":doi, "url":item.get("URL") or (f"https://doi.org/{doi}" if doi else ""), "open_access":None})
    print(f"[Crossref] {len(out)} ham kayıt."); return out


def deduplicate(records, old_dois, old_titles, start, end):
    unique, uncertain = [], []; dois, titles = set(old_dois), set(old_titles)
    for r in records:
        doi, title = norm_doi(r.get("doi")), norm_title(r.get("title"))
        if doi and doi in dois: continue
        if title and title in titles: continue
        if doi: dois.add(doi)
        if title: titles.add(title)
        year = year_of(r.get("year"))
        if not year: uncertain.append(r); continue
        if start.year <= int(year) <= end.year:
            r["doi"] = doi; unique.append(r)
    return unique, uncertain


REVIEW_PROMPT = '''Sen Din Eğitimi (Religious Education / Religionspädagogik) alanında uzman, seçici ve titiz bir akademik hakemsin. Yalnızca Din Eğitimi ve doğrudan ilişkili akademik çalışmaları kabul et.

KABUL KATEGORİLERİ:
1. Din Eğitimi: Din eğitimi bilimi, din öğretimi, dinî öğrenme, karşılaştırmalı din eğitimi, okulda din dersleri, öğretim programları ve materyalleri.
2. Din Eğitimi Felsefesi ve Metodolojisi: Din eğitiminin epistemolojik, ontolojik, hermenötik temelleri, metodolojisi ve araştırma yöntemleri.
3. Eğitim Felsefesi: Yalnızca din, inanç, ahlak veya maneviyatla doğrudan ilişkili eğitim felsefesi.
4. Ahlak ve Değerler Eğitimi: Ahlak eğitimi/gelişimi, değerler ve karakter eğitimi; din-ahlak ilişkisi içindeki eğitimsel süreçler.
5. Dinî Gelişim ve Tecrübe: Dinî gelişim, tecrübe, kimlik ve sosyalleşme; eğitimsel/pedagojik/gelişimsel bağlamda.
6. Estetik, Sanat ve Eğitim: Din eğitiminde sanat, estetik deneyim ve din-sanat-eğitim ilişkisi.

KESİNLİKLE ELE: Eğitim boyutu olmayan saf kelam, hadis, fıkıh, tefsir; genel dinler/mezhepler tarihi, siyasi tarih, etnik kimlik; din/ahlak/maneviyat bağlantısı olmayan genel eğitim; yalnızca başlığında din kelimesi bulunan ilgisiz çalışmalar. Başlık, özet, yayın yeri ve türü birlikte değerlendir. Özet yoksa ve uygunluk açıkça anlaşılamıyorsa reddet. Bilgi uydurma. Sınırda kalanları reddet. Kategori adını yukarıdaki altı addan aynen seç.

Yalnızca geçerli JSON döndür: {"results":[{"id":0,"is_relevant":true,"category":"Din Eğitimi","tr_explanation":"Kaydın desteklediği Türkçe açıklama.","importance":"Din eğitimi açısından gerekçeli önemi."}]}'''


def evaluate(records, api_key, model):
    if not records: print("[Gemini] Yeni aday yok."); return [], True
    accepted, ok_batches, failed_batches = [], 0, 0
    total = (len(records) + BATCH_SIZE - 1) // BATCH_SIZE
    for start in range(0, len(records), BATCH_SIZE):
        batch = records[start:start+BATCH_SIZE]; number = start // BATCH_SIZE + 1
        compact = [{"id":i, "title":r.get("title", ""), "year":r.get("year", ""), "authors":r.get("authors", ""), "venue":r.get("venue", ""), "type":r.get("type", ""), "language":r.get("language", ""), "abstract":(r.get("abstract") or "")[:1600]} for i,r in enumerate(batch)]
        prompt = REVIEW_PROMPT + "\n\nDEĞERLENDİRİLECEK KAYITLAR:\n" + json.dumps(compact, ensure_ascii=False)
        print(f"[Gemini] {number}/{total}. paket değerlendiriliyor...")
        try:
            result = parse_json(call_gemini(api_key, model, prompt))
            if not isinstance(result, dict) or not isinstance(result.get("results"), list): raise ValueError("results listesi bulunamadı")
            done = set()
            for item in result["results"]:
                idx = item.get("id")
                if not isinstance(idx, int) or idx < 0 or idx >= len(batch) or idx in done: continue
                done.add(idx)
                if item.get("is_relevant") is not True: continue
                category = str(item.get("category") or "").strip()
                if category not in CATEGORIES:
                    print("[Gemini] Geçersiz kategori; kayıt reddedildi:", category); continue
                r = batch[idx].copy(); r["category"] = category
                r["tr_explanation"] = display(item.get("tr_explanation"), "Yeterli açıklama üretilemedi.")
                r["importance"] = display(item.get("importance"), "Önemi mevcut bilgilerle belirlenemedi.")
                accepted.append(r)
            ok_batches += 1
        except Exception as e:
            failed_batches += 1; print(f"[Gemini HATA] Paket {number}: {e}")
        time.sleep(2)
    print(f"[Gemini] Başarılı paket: {ok_batches}; başarısız paket: {failed_batches}; uygun çalışma: {len(accepted)}")
    return accepted, ok_batches > 0


def build_report(studies, uncertain, stats, start, end, model):
    date_text, period = end.strftime("%d.%m.%Y"), f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"
    groups = {c:[] for c in CATEGORIES}
    for s in studies:
        if s.get("category") in groups: groups[s["category"]].append(s)
    lines = ["# Din Eğitimi ve İlişkili Alanlar – Akademik Literatür Bülteni", "", f"- **Rapor tarihi:** {date_text}", f"- **Tarama dönemi:** {period}", f"- **OpenAlex ham kayıt:** {stats['openalex']}", f"- **Crossref ham kayıt:** {stats['crossref']}", f"- **Toplam ham aday:** {stats['total']}", f"- **Tekil aday:** {stats['unique']}", f"- **Uygun bulunan:** {len(studies)}", f"- **Yılı doğrulanamayan:** {len(uncertain)}", f"- **Gemini modeli:** {model}", "", "> Bu bülten otomatik ön taramadır. Akademik kullanım öncesinde yayınların özgün metinleri ve bibliyografik bilgileri kontrol edilmelidir.", ""]
    h = ["<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'><style>body{font-family:Arial;line-height:1.6;color:#263238;max-width:900px;margin:24px auto;padding:0 18px}h1{color:#17365d}h2{color:#245a83;margin-top:28px}.card{background:#f6f8fa;border-left:4px solid #3977a8;padding:14px;margin:14px 0}.meta{font-size:13px}.section{background:white;padding:9px;margin-top:8px;border:1px solid #e4e8ec}a{overflow-wrap:anywhere}</style></head><body>", f"<h1>Din Eğitimi Akademik Literatür Bülteni</h1><p>Rapor: {html.escape(date_text)} | Dönem: {html.escape(period)} | Ham aday: {stats['total']} | Uygun: {len(studies)}<br>Gemini modeli: {html.escape(model)}</p>"]
    for cat in CATEGORIES:
        lines += [f"## {cat}", ""]; h.append(f"<h2>{html.escape(cat)}</h2>")
        if not groups[cat]:
            lines += ["Bu kategoride uygun yeni çalışma tespit edilmedi.", ""]; h.append("<p><em>Bu kategoride uygun yeni çalışma tespit edilmedi.</em></p>"); continue
        for s in groups[cat]:
            title, authors, yr, venue = display(s.get("title")), display(s.get("authors")), display(s.get("year")), display(s.get("venue"))
            typ, lang, doi = display(s.get("type")), display(s.get("language")), display(s.get("doi"), "Belirtilmemiş")
            abstract = display(s.get("abstract"), "Özgün özet kayıtta bulunamadı."); explanation = display(s.get("tr_explanation")); importance = display(s.get("importance"))
            link = s.get("url") or ""; oa = "Açık erişim (OpenAlex kaydı)" if s.get("open_access") is True else "Açık erişim doğrulanmadı"
            lines += [f"### {title}", f"- **Yazar(lar):** {authors}", f"- **Yayın yılı:** {yr}", f"- **Dergi / yayın:** {venue}", f"- **Yayın türü:** {typ}", f"- **Dil:** {lang}", f"- **DOI:** {doi}", f"- **Erişim:** {oa}", f"- **Veri tabanı:** {s.get('source','')}", f"- **Bağlantı:** {link or 'Bağlantı bulunamadı'}", "", "**Özgün özet:**", abstract, "", "**Türkçe açıklama:**", explanation, "", "**Din eğitimi açısından önemi:**", importance, "", "---", ""]
            safe_link = html.escape(link, quote=True); link_html = f"<a href='{safe_link}'>{safe_link}</a>" if safe_link else "Bağlantı bulunamadı"
            h.append(f"<div class='card'><h3>{html.escape(title)}</h3><div class='meta'><b>Yazar:</b> {html.escape(authors)}<br><b>Yıl:</b> {html.escape(yr)}<br><b>Yayın:</b> {html.escape(venue)}<br><b>Tür:</b> {html.escape(typ)}<br><b>Dil:</b> {html.escape(lang)}<br><b>DOI:</b> {html.escape(doi)}<br><b>Erişim:</b> {html.escape(oa)}<br><b>Kaynak:</b> {html.escape(s.get('source',''))}<br><b>Bağlantı:</b> {link_html}</div><div class='section'><b>Özgün özet:</b><br>{html.escape(abstract)}</div><div class='section'><b>Türkçe açıklama:</b><br>{html.escape(explanation)}</div><div class='section'><b>Din eğitimi açısından önemi:</b><br>{html.escape(importance)}</div></div>")
    if uncertain:
        lines += ["## Yayın yılı doğrulanamayan kayıtlar", "", "Tarih aralığı doğrulanamadığı için ana listeye alınmayan kayıtlar:", ""]
        h.append("<h2>Yayın yılı doğrulanamayan kayıtlar</h2><ul>")
        for r in uncertain[:40]:
            title = display(r.get("title")); lines.append(f"- {title} ({r.get('source','')})"); h.append(f"<li>{html.escape(title)} ({html.escape(r.get('source',''))})</li>")
        h.append("</ul>")
    return "\n".join(lines), "\n".join(h) + "</body></html>"


def send_email(subject, text_body, html_body):
    address = os.environ.get("GMAIL_ADDRESS", "").strip(); password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    if not address or not password:
        print("[E-posta] Gmail secrets eksik; e-posta gönderilmedi."); return False
    msg = MIMEMultipart("alternative"); msg["Subject"] = subject; msg["From"] = address; msg["To"] = address
    msg.attach(MIMEText(text_body, "plain", "utf-8")); msg.attach(MIMEText(html_body, "html", "utf-8"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=40) as server:
            server.login(address, password); server.sendmail(address, [address], msg.as_string())
        print("[E-posta] Başarıyla gönderildi."); return True
    except Exception as e:
        print("[E-posta HATA]", e); return False


def create_issue(title, body):
    token, repo = os.environ.get("GITHUB_TOKEN", "").strip(), os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        print("[GitHub] Token/repository yok; Issue oluşturulmadı."); return False
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"}
    payload = json.dumps({"title":title, "body":body}, ensure_ascii=False).encode("utf-8")
    data = http_json(f"https://api.github.com/repos/{repo}/issues", headers=headers, data=payload)
    if isinstance(data, dict) and data.get("html_url"):
        print("[GitHub] Issue oluşturuldu:", data["html_url"]); return True
    print("[GitHub HATA]", data.get("_error", data)); return False


def main():
    print("=" * 65); print("GECE AJANI – DİN EĞİTİMİ AKADEMİK LİTERATÜR TARAMASI"); print("=" * 65)
    now = turkey_now()
    try: start = now.replace(year=now.year - 5)
    except ValueError: start = now - timedelta(days=1826)
    print(f"[Tarih] {start:%d.%m.%Y} – {now:%d.%m.%Y}")
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key: raise RuntimeError("GEMINI_API_KEY GitHub Secrets içinde bulunamadı.")
    print("[Gemini] Erişilebilir modeller API üzerinden kontrol ediliyor...")
    model = discover_gemini_model(api_key)
    old_dois, old_titles = fetch_previous()
    openalex = search_openalex(start, now); crossref = search_crossref(start, now); records = openalex + crossref
    stats = {"openalex":len(openalex), "crossref":len(crossref), "total":len(records)}
    print(f"[Toplam] {len(records)} ham kayıt.")
    if not records:
        print("[Sonuç] Kayıt bulunamadı; rapor gönderilmedi."); return
    unique, uncertain = deduplicate(records, old_dois, old_titles, start, now); stats["unique"] = len(unique)
    print(f"[Tekilleştirme] {len(unique)} aday; {len(uncertain)} tarihi belirsiz kayıt.")
    studies, gemini_ok = evaluate(unique, api_key, model)
    if unique and not gemini_ok:
        raise RuntimeError("Gemini hiçbir paketi değerlendiremedi. Rapor gönderilmedi; Gemini hata satırlarını kontrol edin.")
    text_report, html_report = build_report(studies, uncertain, stats, start, now, model)
    day = now.strftime("%d.%m.%Y")
    email_ok = send_email(f"Gece Ajanı – Din Eğitimi Akademik Literatür Bülteni – {day}", text_report, html_report)
    issue_ok = create_issue(f"Din Eğitimi Akademik Literatür Raporu – {day}", text_report)
    print("=" * 65); print("AJAN TAMAMLANDI"); print("Gemini modeli:", model); print("Uygun çalışma:", len(studies)); print("E-posta:", email_ok); print("GitHub Issue:", issue_ok); print("=" * 65)

if __name__ == "__main__":
    main()
