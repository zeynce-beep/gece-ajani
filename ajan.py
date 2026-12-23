import os
import re
import json
import time
import html
import smtplib
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

USER_AGENT = "AcademicLiteratureAgent/1.0 (mailto:academic-agent@example.com)"
TZ_TR = timezone(timedelta(hours=3))

source_status = []
used_models = []


# --------------------------------------------------
# GENEL YARDIMCI FONKSIYONLAR
# --------------------------------------------------

def fetch_json(url, timeout=40):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json"
        }
    )

    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def load_interest_areas():
    if not os.path.exists("ilgi_alanlari.txt"):
        return []

    with open("ilgi_alanlari.txt", "r", encoding="utf-8") as f:
        return [
            line.strip()
            for line in f
            if line.strip() and not line.strip().startswith("#")
        ]


def load_sources():
    sources = []

    if not os.path.exists("kaynaklar.txt"):
        return sources

    with open("kaynaklar.txt", "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()

            if not line or line.startswith("#"):
                continue

            parts = line.split("|", 2)

            if len(parts) == 3:
                sources.append({
                    "type": parts[0].strip().upper(),
                    "name": parts[1].strip(),
                    "url": parts[2].strip()
                })

    return sources


def clean_text(value):
    if not value:
        return ""

    value = html.unescape(str(value))
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)

    return value.strip()


def abstract_from_openalex(inverted_index):
    if not isinstance(inverted_index, dict):
        return ""

    words = []

    for word, positions in inverted_index.items():
        for position in positions:
            words.append((position, word))

    words.sort(key=lambda x: x[0])

    return " ".join(word for _, word in words)


def normalize_doi(doi):
    if not doi:
        return ""

    doi = str(doi).strip()
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi, flags=re.I)
    doi = doi.replace("doi:", "").strip()

    return doi.lower()


def make_item(title, authors, year, journal, doi, url, abstract,
              source, language="", oa_status="Bilinmiyor"):

    doi = normalize_doi(doi)

    if doi:
        link = "https://doi.org/" + doi
    else:
        link = url or ""

    return {
        "title": clean_text(title),
        "authors": clean_text(authors),
        "year": str(year or ""),
        "journal": clean_text(journal),
        "doi": doi,
        "link": link,
        "abstract": clean_text(abstract),
        "source": source,
        "language": language or "Belirtilmemiş",
        "oa_status": oa_status
    }


# --------------------------------------------------
# CROSSREF TARAMASI
# --------------------------------------------------

def search_crossref(query, from_date, rows=30):
    items = []

    params = {
        "query.bibliographic": query,
        "filter": f"from-pub-date:{from_date}",
        "rows": rows,
        "select": "DOI,title,author,published,created,container-title,URL,abstract,type",
        "mailto": os.environ.get("GMAIL_ADDRESS", "")
    }

    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)

    try:
        data = fetch_json(url)
        records = data.get("message", {}).get("items", [])

        for record in records:
            titles = record.get("title", [])
            if not titles:
                continue

            title = titles[0]

            authors = []
            for author in record.get("author", []):
                name = " ".join(
                    part for part in [
                        author.get("given", ""),
                        author.get("family", "")
                    ] if part
                )
                if name:
                    authors.append(name)

            date_parts = (
                record.get("published", {}).get("date-parts")
                or record.get("created", {}).get("date-parts")
                or [[]]
            )

            year = date_parts[0][0] if date_parts[0] else ""

            journals = record.get("container-title", [])
            journal = journals[0] if journals else ""

            items.append(make_item(
                title=title,
                authors=", ".join(authors),
                year=year,
                journal=journal,
                doi=record.get("DOI", ""),
                url=record.get("URL", ""),
                abstract=record.get("abstract", ""),
                source="Crossref",
                oa_status="Açık erişim durumu ayrıca doğrulanmadı"
            ))

        source_status.append(
            f"Crossref ({query}): {len(items)} kayıt."
        )

    except Exception as e:
        source_status.append(
            f"Crossref ({query}): Hata - {str(e)[:180]}"
        )

    return items


# --------------------------------------------------
# OPENALEX TARAMASI
# --------------------------------------------------

def search_openalex(query, from_date, rows=30):
    items = []

    params = {
        "search": query,
        "filter": f"from_publication_date:{from_date}",
        "per-page": rows,
        "mailto": os.environ.get("GMAIL_ADDRESS", "")
    }

    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)

    try:
        data = fetch_json(url)

        for record in data.get("results", []):
            title = record.get("display_name", "")

            if not title:
                continue

            authors = []
            for author in record.get("authorships", []):
                name = author.get("author", {}).get("display_name", "")
                if name:
                    authors.append(name)

            primary = record.get("primary_location") or {}
            source = primary.get("source") or {}

            journal = source.get("display_name", "")

            oa = record.get("open_access") or {}
            if oa.get("is_oa"):
                oa_status = "Açık erişim kaydı var"
            else:
                oa_status = "Açık erişim kaydı bulunamadı"

            abstract = abstract_from_openalex(
                record.get("abstract_inverted_index")
            )

            items.append(make_item(
                title=title,
                authors=", ".join(authors),
                year=record.get("publication_year", ""),
                journal=journal,
                doi=record.get("doi", ""),
                url=record.get("id", ""),
                abstract=abstract,
                source="OpenAlex",
                language="Belirtilmemiş",
                oa_status=oa_status
            ))

        source_status.append(
            f"OpenAlex ({query}): {len(items)} kayıt."
        )

    except Exception as e:
        source_status.append(
            f"OpenAlex ({query}): Hata - {str(e)[:180]}"
        )

    return items


# --------------------------------------------------
# DERGI BAZLI TARAMA
# --------------------------------------------------

def search_journal(journal_name, from_date):
    return search_crossref(
        query=journal_name,
        from_date=from_date,
        rows=20
    )


# --------------------------------------------------
# GOOGLE NEWS AKADEMIK RSS TARAMASI
# --------------------------------------------------

def search_google_news(query):
    items = []

    params = {
        "q": query + " (journal OR research OR study OR thesis)",
        "hl": "en",
        "gl": "US",
        "ceid": "US:en"
    }

    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(params)

    try:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT}
        )

        with urllib.request.urlopen(request, timeout=30) as response:
            root = ET.fromstring(response.read())

        for entry in root.findall(".//item")[:10]:
            title = clean_text(entry.findtext("title", ""))
            link = entry.findtext("link", "")
            date = entry.findtext("pubDate", "")
            description = clean_text(entry.findtext("description", ""))

            if title and link:
                items.append(make_item(
                    title=title,
                    authors="",
                    year="",
                    journal="",
                    doi="",
                    url=link,
                    abstract=description,
                    source="Google News akademik keşif",
                    language="Belirtilmemiş"
                ))

        source_status.append(
            f"Google News ({query}): {len(items)} kayıt."
        )

    except Exception as e:
        source_status.append(
            f"Google News ({query}): Hata - {str(e)[:180]}"
        )

    return items


# --------------------------------------------------
# TEKRAR EDEN YAYINLARI AYIKLAMA
# --------------------------------------------------

def item_key(item):
    if item.get("doi"):
        return "doi:" + item["doi"]

    if item.get("link"):
        return "url:" + item["link"].rstrip("/").lower()

    title = re.sub(
        r"[^a-z0-9ğüşöçıİ]+",
        "",
        item.get("title", "").lower()
    )

    return "title:" + title


def get_seen_items(github_repo, github_token):
    seen = set()

    if not github_repo or not github_token:
        return seen

    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT
    }

    # Son 100 issue taranır.
    for page in range(1, 3):
        url = (
            f"https://api.github.com/repos/{github_repo}/issues"
            f"?state=all&per_page=100&page={page}"
        )

        try:
            request = urllib.request.Request(url, headers=headers)

            with urllib.request.urlopen(request, timeout=30) as response:
                issues = json.loads(response.read().decode("utf-8"))

            if not issues:
                break

            for issue in issues:
                body = issue.get("body") or ""

                for doi in re.findall(
                    r"(?:doi\.org/|DOI:\s*)(10\.\d{4,9}/[-._;()/:A-Z0-9]+)",
                    body,
                    flags=re.I
                ):
                    seen.add("doi:" + normalize_doi(doi))

                for url_match in re.findall(
                    r"https?://[^\s\)\]>]+",
                    body
                ):
                    seen.add("url:" + url_match.rstrip("/").lower())

        except Exception as e:
            source_status.append(
                f"Geçmiş kayıtlar okunamadı: {str(e)[:150]}"
            )
            break

    return seen


# --------------------------------------------------
# GEMINI ILE TURKCE AKADEMIK OZET
# --------------------------------------------------

def call_gemini(prompt, api_key, model_name):
    if not api_key:
        return ""

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + model_name
        + ":generateContent"
    )

    body = json.dumps({
        "contents": [{
            "parts": [{"text": prompt}]
        }]
    }).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            result = json.loads(response.read().decode("utf-8"))

        candidates = result.get("candidates", [])
        if not candidates:
            return ""

        parts = candidates[0].get("content", {}).get("parts", [])
        answer = "".join(part.get("text", "") for part in parts)

        if model_name not in used_models:
            used_models.append(model_name)

        return answer

    except Exception as e:
        source_status.append(
            f"Gemini özeti hazırlanamadı: {str(e)[:180]}"
        )
        return ""


def summarize_batch(items, api_key, model_name):
    if not items:
        return {}

    if not api_key:
        return {}

    payload = []

    for index, item in enumerate(items):
        payload.append({
            "id": index,
            "title": item["title"],
            "abstract": item["abstract"][:1800]
        })

    prompt = f"""
Sen akademik literatür değerlendirme asistanısın.

Aşağıdaki akademik çalışmaların başlıklarını ve özetlerini incele.
Her çalışma için Türkçe, akademik ve tarafsız bir açıklama hazırla.

Kurallar:
- Yalnızca verilen bilgilere dayan.
- Özetinde bulunmayan yöntem, bulgu veya sonuç uydurma.
- Özet yoksa bunu açıkça belirt.
- Her çalışma için araştırma konusunu ve temel katkısını açıkla.
- Çalışmanın din eğitimi, eğitim felsefesi, estetik, ahlak eğitimi,
  hermeneutik veya araştırma yöntemleriyle ilişkisini değerlendir.
- İlgisi zayıfsa bunu da belirt.
- Verilen ID numaralarını değiştirme.
- Yalnızca geçerli JSON döndür.

Biçim:
[
  {{"id": 0, "summary": "Türkçe açıklama"}}
]

Çalışmalar:
{json.dumps(payload, ensure_ascii=False)}
"""

    response = call_gemini(prompt, api_key, model_name)

    if not response:
        return {}

    try:
        match = re.search(r"\[\s*\{.*\}\s*\]", response, re.S)
        if match:
            data = json.loads(match.group(0))
        else:
            data = json.loads(response)

        return {
            row["id"]: row.get("summary", "")
            for row in data
            if isinstance(row.get("id"), int)
        }

    except Exception:
        return {}


# --------------------------------------------------
# E-POSTA
# --------------------------------------------------

def send_email(subject, body):
    user = os.environ.get("GMAIL_ADDRESS")
    password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")

    if not user or not password:
        print("Gmail bilgileri eksik; e-posta gönderilmedi.")
        return

    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = user
    message["To"] = user

    message.attach(MIMEText(body, "plain", "utf-8"))

    html_body = html.escape(body)
    html_body = html_body.replace("\n", "<br>")

    message.attach(
        MIMEText(
            "<html><body>" + html_body + "</body></html>",
            "html",
            "utf-8"
        )
    )

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
            server.login(user, password)
            server.sendmail(user, [user], message.as_string())

        print("E-posta gönderildi.")

    except Exception as e:
        print(f"E-posta gönderim hatası: {e}")


# --------------------------------------------------
# GITHUB ISSUE
# --------------------------------------------------

def create_github_issue(title, body, github_repo, github_token):
    if not github_repo or not github_token:
        return None

    url = f"https://api.github.com/repos/{github_repo}/issues"

    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json"
    }

    payload = {
        "title": title,
        "body": body
    }

    try:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST"
        )

        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))

        return data.get("html_url")

    except Exception as e:
        print(f"GitHub Issue oluşturulamadı: {e}")
        return None


# --------------------------------------------------
# RAPOR OLUSTURMA
# --------------------------------------------------

def build_report(items, summaries, interests, today):
    lines = []

    lines.append("# Günlük Akademik Literatür Raporu")
    lines.append(f"Tarih: {today}")
    lines.append("")
    lines.append(f"Bulunan yeni çalışma sayısı: {len(items)}")
    lines.append("")
    lines.append(
        "Tarama dilleri: Türkçe, İngilizce ve Almanca"
    )
    lines.append("")
    lines.append(
        "Not: Tam metnine erişilemeyen çalışmalar da "
        "bibliyografik kayıtlarıyla rapora dahil edilmiştir."
    )
    lines.append("")

    if interests:
        lines.append("## Takip Edilen Araştırma Alanları")
        for interest in interests:
            lines.append(f"- {interest}")
        lines.append("")

    lines.append("## Yeni Akademik Çalışmalar")
    lines.append("")

    if not items:
        lines.append(
            "Bu taramada yeni bibliyografik kayıt bulunamadı."
        )

    for index, item in enumerate(items, start=1):
        lines.append(f"### {index}. {item['title']}")
        lines.append("")

        if item["authors"]:
            lines.append(f"**Yazarlar:** {item['authors']}")

        if item["year"]:
            lines.append(f"**Yayın yılı:** {item['year']}")

        if item["journal"]:
            lines.append(f"**Dergi / Yayın:** {item['journal']}")

        if item["doi"]:
            lines.append(f"**DOI:** https://doi.org/{item['doi']}")

        if item["link"]:
            lines.append(f"**Bağlantı:** {item['link']}")

        lines.append(f"**Bulunduğu kaynak:** {item['source']}")
        lines.append(f"**Erişim bilgisi:** {item['oa_status']}")

        if item["abstract"]:
            lines.append("")
            lines.append("**Orijinal özet:**")
            lines.append(item["abstract"][:2500])

        summary = summaries.get(index - 1, "")

        if summary:
            lines.append("")
            lines.append("**Türkçe akademik değerlendirme:**")
            lines.append(summary)

        elif not item["abstract"]:
            lines.append("")
            lines.append(
                "Özet bilgisine ulaşılamadı. Bibliyografik kayıt "
                "ilgi alanlarıyla ilişkisi bakımından incelenmelidir."
            )

        lines.append("")
        lines.append("---")
        lines.append("")

    lines.append("## Kaynakların Çalışma Durumu")
    lines.append("")

    for status in source_status:
        lines.append("- " + status)

    if used_models:
        lines.append("")
        lines.append(
            "**Kullanılan Gemini modeli:** " + ", ".join(used_models)
        )

    lines.append("")
    lines.append(
        "Bu rapor otomatik bibliyografik tarama sonucudur. "
        "Yayınların akademik uygunluğu ve tam metin erişimi "
        "kaynakların kendi sayfalarından ayrıca doğrulanmalıdır."
    )

    return "\n".join(lines)


# --------------------------------------------------
# ANA ISLEM
# --------------------------------------------------

def main():
    now = datetime.now(TZ_TR)
    today = now.strftime("%d.%m.%Y")

    # Son 14 günlük yayın kayıtları taranır.
    from_date = (now - timedelta(days=14)).strftime("%Y-%m-%d")

    github_repo = os.environ.get("GITHUB_REPOSITORY", "")
    github_token = os.environ.get("GITHUB_TOKEN", "")
    gemini_key = os.environ.get("GEMINI_API_KEY", "")

    gemini_model = os.environ.get(
        "GEMINI_MODEL",
        "gemini-2.5-flash"
    )

    interests = load_interest_areas()
    sources = load_sources()

    print("Akademik literatür taraması başlıyor.")
    print(f"{len(interests)} ilgi alanı yüklendi.")
    print(f"{len(sources)} kaynak tanımı yüklendi.")

    all_items = []

    # İlgi alanlarını OpenAlex ve Crossref'te ara.
    # Üç dildeki terimler ayrı ayrı taranır.
    for interest in interests:
        print(f"Aranıyor: {interest}")

        all_items.extend(
            search_openalex(interest, from_date, rows=25)
        )

        all_items.extend(
            search_crossref(interest, from_date, rows=25)
        )

        time.sleep(1)

    # Kaynak dosyasındaki dergi adlarını Crossref'te ara.
    for source in sources:
        if source["type"] == "JOURNAL":
            print(f"Dergi taranıyor: {source['name']}")

            all_items.extend(
                search_journal(source["name"], from_date)
            )

            time.sleep(1)

        elif source["type"] == "API":
            if source["name"].lower() in ["openalex", "crossref"]:
                source_status.append(
                    f"{source['name']}: İlgi alanı sorgularında kullanıldı."
                )
            else:
                source_status.append(
                    f"{source['name']}: Kaynak envanterinde kayıtlı; "
                    "bu sürümde doğrudan API sorgusu uygulanmıyor."
                )

        elif source["type"] == "CATALOG":
            source_status.append(
                f"{source['name']}: Katalog olarak kayıtlı; "
                "bu sürümde otomatik katalog taraması yapılmıyor."
            )

    # Google News akademik keşif taraması.
    # Her satır ayrı bir sorgu olarak kullanılır.
    for interest in interests:
        all_items.extend(search_google_news(interest))
        time.sleep(1)

    # Aynı DOI veya URL ile gelen kayıtları birleştir.
    unique_items = []
    current_keys = set()

    for item in all_items:
        key = item_key(item)

        if key and key not in current_keys:
            current_keys.add(key)
            unique_items.append(item)

    print(f"Tekilleştirme sonrası kayıt: {len(unique_items)}")

    # Önceki GitHub raporlarında bulunan çalışmaları çıkar.
    seen = get_seen_items(github_repo, github_token)

    new_items = []

    for item in unique_items:
        key = item_key(item)

        if key not in seen:
            new_items.append(item)

    # Çok büyük günlük raporları sınırlamak için üst sınır.
    # Kayıtlar bibliyografik olarak korunur; Gemini seçimiyle elenmez.
    new_items = new_items[:100]

    print(f"Yeni kayıt sayısı: {len(new_items)}")

    # Gemini değerlendirmesi 15'li gruplar halinde yapılır.
    summaries = {}

    if gemini_key:
        for start in range(0, len(new_items), 15):
            batch = new_items[start:start + 15]

            batch_summaries = summarize_batch(
                batch,
                gemini_key,
                gemini_model
            )

            for local_id, summary in batch_summaries.items():
                summaries[start + local_id] = summary

            time.sleep(3)

    # Raporu hazırla.
    report = build_report(
        new_items,
        summaries,
        interests,
        today
    )

    issue_title = f"Akademik Literatür Raporu - {today}"

    # GitHub Issue olarak arşivle.
    issue_url = create_github_issue(
        issue_title,
        report,
        github_repo,
        github_token
    )

    if issue_url:
        report += "\n\nGitHub arşiv bağlantısı: " + issue_url

    # E-posta gönder.
    send_email(issue_title, report)

    print("Akademik literatür taraması tamamlandı.")


if __name__ == "__main__":
    main()
