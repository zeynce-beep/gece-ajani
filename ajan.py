import os
import re
import html
import json
import time
import smtplib
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
TZ_TR = timezone(timedelta(hours=3))

source_status = []
used_models = []

class HTMLTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.result = []
        self.skip = False

    def handle_starttag(self, tag, attrs):
        if tag.lower() in ["script", "style", "noscript", "svg", "nav", "footer", "header"]:
            self.skip = True
        elif tag.lower() in ["p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr"]:
            self.result.append(" ")

    def handle_endtag(self, tag):
        if tag.lower() in ["script", "style", "noscript", "svg", "nav", "footer", "header"]:
            self.skip = False

    def handle_data(self, data):
        if not self.skip:
            self.result.append(data)

    def get_text(self):
        text = "".join(self.result)
        text = re.sub(r"\s+", " ", text)
        return text.strip()

def strip_html(html_str):
    if not html_str:
        return ""
    parser = HTMLTextExtractor()
    try:
        parser.feed(html_str)
        return parser.get_text()
    except Exception:
        clean = re.sub(r"<[^>]+>", " ", html_str)
        return re.sub(r"\s+", " ", clean).strip()

def fetch_url(url, headers=None, timeout=30, retries=2):
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    
    req = urllib.request.Request(url, headers=req_headers)
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read()
        except Exception as e:
            if attempt == retries:
                raise e
            time.sleep(2)

def fetch_web_page_text(url):
    try:
        raw_bytes = fetch_url(url, timeout=30, retries=2)
        if "/eskiler/" in url:
            try:
                content = raw_bytes.decode("windows-1254")
            except Exception:
                content = raw_bytes.decode("utf-8", errors="replace")
        else:
            try:
                content = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                content = raw_bytes.decode("windows-1254", errors="replace")
        
        plain_text = strip_html(content)
        return plain_text[:1500]
    except Exception as e:
        print(f"Uyarı: Sayfa metni alınamadı ({url}): {e}", flush=True)
        return ""

def load_interest_areas():
    if not os.path.exists("ilgi_alanlari.txt"):
        return []
    with open("ilgi_alanlari.txt", "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]

def load_custom_rss_sources():
    if not os.path.exists("kaynaklar.txt"):
        return []
    with open("kaynaklar.txt", "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]

def get_seen_urls(github_repo, github_token):
    if not github_repo or not github_token:
        return set()
    print("Geçmiş issue'lar okunuyor (tekrar engelleme)...", flush=True)
    seen_urls = set()
    api_url = f"https://api.github.com/repos/{github_repo}/issues?state=all&per_page=7"
    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT
    }
    try:
        raw = fetch_url(api_url, headers=headers, timeout=30, retries=2)
        issues = json.loads(raw.decode("utf-8"))
        for issue in issues:
            body = issue.get("body", "")
            found = re.findall(r'https?://[^\s\)\]<"]+', body)
            for u in found:
                seen_urls.add(u.strip())
        print(f"Geçmişten {len(seen_urls)} adet benzersiz bağlantı tarandı.", flush=True)
    except Exception as e:
        print(f"Geçmiş issue'lar okunamadı (devam ediliyor): {e}", flush=True)
    return seen_urls

def scrape_resmi_gazete(today_str):
    items = []
    url = f"https://www.resmigazete.gov.tr/fihrist?tarih={today_str}"
    try:
        raw = fetch_url(url, timeout=30, retries=2)
        try:
            html_text = raw.decode("utf-8")
        except UnicodeDecodeError:
            html_text = raw.decode("windows-1254", errors="replace")

        matches = re.findall(r'<div[^>]*class=["\'][^"\']*fihrist-item[^"\']*["\'][^>]*>(.*?)</div>', html_text, re.DOTALL | re.IGNORECASE)
        for m in matches:
            a_match = re.search(r'<a\s+(?:[^>]*?\s+)?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', m, re.DOTALL | re.IGNORECASE)
            if a_match:
                link = a_match.group(1).strip()
                title = strip_html(a_match.group(2)).strip()
                title = re.sub(r'^[–\-\s]+', '', title)
                if not link.startswith("http"):
                    link = urllib.parse.urljoin("https://www.resmigazete.gov.tr", link)
                if title:
                    items.append({
                        "title": title,
                        "link": link,
                        "date": today_str,
                        "source": "Resmî Gazete",
                        "summary": title[:200]
                    })
        source_status.append(f"Resmî Gazete: {len(items)} madde alındı.")
    except Exception as e:
        source_status.append(f"Resmî Gazete: Hata oluştu ({e})")
    return items

def parse_rss_feed(url, source_name, max_items=10):
    items = []
    try:
        raw = fetch_url(url, timeout=30, retries=2)
        root = ET.fromstring(raw)
        
        channel = root.find("channel")
        entries = channel.findall("item") if channel is not None else root.findall("{http://www.w3.org/2005/Atom}entry")
        
        for entry in entries[:max_items]:
            title = ""
            link = ""
            pub_date = ""
            desc = ""

            t_elem = entry.find("title") or entry.find("{http://www.w3.org/2005/Atom}title")
            if t_elem is not None and t_elem.text:
                title = strip_html(t_elem.text)

            l_elem = entry.find("link")
            if l_elem is not None:
                link = l_elem.attrib.get("href") if "href" in l_elem.attrib else l_elem.text
            if not link:
                l_atom = entry.find("{http://www.w3.org/2005/Atom}link")
                if l_atom is not None:
                    link = l_atom.attrib.get("href", "")

            d_elem = entry.find("pubDate") or entry.find("{http://www.w3.org/2005/Atom}updated") or entry.find("{http://www.w3.org/2005/Atom}published")
            if d_elem is not None and d_elem.text:
                pub_date = d_elem.text.strip()

            desc_elem = entry.find("description") or entry.find("{http://www.w3.org/2005/Atom}summary") or entry.find("{http://www.w3.org/2005/Atom}content")
            if desc_elem is not None and desc_elem.text:
                desc = strip_html(desc_elem.text)

            if title and link:
                items.append({
                    "title": title,
                    "link": link.strip(),
                    "date": pub_date,
                    "source": source_name,
                    "summary": desc[:200] if desc else title[:200]
                })
        source_status.append(f"{source_name}: {len(items)} madde alındı.")
    except Exception as e:
        source_status.append(f"{source_name}: Hata oluştu ({e})")
    return items

def scrape_google_news(area):
    encoded_query = urllib.parse.quote(f"{area} when:1d")
    url = f"https://news.google.com/rss/search?q={encoded_query}&hl=tr&gl=TR&ceid=TR:tr"
    return parse_rss_feed(url, f"Google Haberler ({area})", max_items=5)

def call_gemini(prompt, api_key, model_name, fallback_model_name):
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json"
    }
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")

    models_to_try = [model_name, model_name, model_name, fallback_model_name]
    
    for idx, current_model in enumerate(models_to_try):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{current_model}:generateContent"
        try:
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=180) as resp:
                resp_json = json.loads(resp.read().decode("utf-8"))
                candidates = resp_json.get("candidates", [])
                if not candidates:
                    raise Exception("Gemini boş yanıt döndürdü.")
                parts = candidates[0].get("content", {}).get("parts", [])
                full_text = "".join([p.get("text", "") for p in parts])
                if current_model not in used_models:
                    used_models.append(current_model)
                return full_text
        except Exception as e:
            print(f"Gemini çağrı hatası ({current_model}, deneme {idx+1}): {e}", flush=True)
            if idx < 2:
                time.sleep(20)
            elif idx == 2:
                print(f"Yedek modele geçiliyor: {fallback_model_name}", flush=True)
                time.sleep(5)
            else:
                raise e

def send_email(subject, markdown_body, issue_url):
    user = os.environ.get("GMAIL_ADDRESS")
    password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not user or not password:
        print("Gmail bilgileri eksik, e-posta gönderimi atlandı.", flush=True)
        return

    print("Gmail üzerinden e-posta gönderiliyor...", flush=True)
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = user

    text_part = f"{markdown_body}\n\nGitHub Issue: {issue_url}"

    html_content = html.escape(markdown_body)
    html_content = re.sub(r"^### (.*?)$", r"<h3>\1</h3>", html_content, flags=re.MULTILINE)
    html_content = re.sub(r"\*\*\[(.*?)\]\((.*?)\)\*\*", r'<strong><a href="\2">\1</a></strong>', html_content)
    html_content = html_content.replace("\n", "<br/>")

    html_part = f"""<html><body>
    {html_content}
    <hr/>
    <p><a href="{issue_url}">GitHub Issue Üzerinde Görüntüle</a></p>
    </body></html>"""

    msg.attach(MIMEText(text_part, "plain", "utf-8"))
    msg.attach(MIMEText(html_part, "html", "utf-8"))

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
            server.login(user, password)
            server.sendmail(user, [user], msg.as_string())
        print("E-posta başarıyla gönderildi.", flush=True)
    except Exception as e:
        print(f"E-posta gönderiminde hata: {e}", flush=True)

def create_github_issue(title, body, github_repo, github_token, repo_owner):
    if not github_repo or not github_token:
        print("GitHub repo/token bilgisi yok, issue açılamadı.", flush=True)
        return None
    print("GitHub issue oluşturuluyor...", flush=True)
    url = f"https://api.github.com/repos/{github_repo}/issues"
    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json"
    }
    payload = {"title": title, "body": body}
    if repo_owner:
        payload["assignees"] = [repo_owner]

    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            issue_url = data.get("html_url", "")
            print(f"Issue açıldı: {issue_url}", flush=True)
            return issue_url
    except Exception as e:
        print(f"Issue açılamadı: {e}", flush=True)
        return None

def main():
    now_tr = datetime.now(TZ_TR)
    today_str = now_tr.strftime("%Y-%m-%d")
    today_display = now_tr.strftime("%d.%m.%Y")

    github_repo = os.environ.get("GITHUB_REPOSITORY", "")
    github_token = os.environ.get("GITHUB_TOKEN", "")
    repo_owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    gemini_model = os.environ.get("GEMINI_MODEL", "gemini-4-hydrogen")
    gemini_fallback = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.8-flash")

    print(f"Güne başlanıyor: {today_display} (TR)", flush=True)

    interest_areas = load_interest_areas()
    print(f"{len(interest_areas)} ilgi alanı yüklendi.", flush=True)

    seen_urls = get_seen_urls(github_repo, github_token)

    all_raw_items = []

    print("Resmî Gazete okunuyor...", flush=True)
    all_raw_items.extend(scrape_resmi_gazete(today_str))

    print("OGM RSS okunuyor...", flush=True)
    ogm_url = "https://ogm.meb.gov.tr/meb_iys_dosyalar/xml/rss_duyurular.xml"
    all_raw_items.extend(parse_rss_feed(ogm_url, "OGM Duyurular", max_items=15))

    print("Google Haberler RSS okunuyor...", flush=True)
    for area in interest_areas:
        all_raw_items.extend(scrape_google_news(area))

    custom_sources = load_custom_rss_sources()
    if custom_sources:
        print(f"{len(custom_sources)} ek RSS kaynağı okunuyor...", flush=True)
        for c_url in custom_sources:
            all_raw_items.extend(parse_rss_feed(c_url, f"Özel RSS ({c_url[:30]}...)", max_items=10))

    deduped_items = []
    seen_in_current_run = set()
    for item in all_raw_items:
        lnk = item["link"].strip()
        if lnk and lnk not in seen_urls and lnk not in seen_in_current_run:
            seen_in_current_run.add(lnk)
            deduped_items.append(item)

    collected_items = deduped_items[:60]
    print(f"Toplam {len(collected_items)} yeni madde belirlendi (en fazla 60).", flush=True)

    if not collected_items:
        report = "Bugün için yeni bir madde bulunamadı.\n\n### Kaynak Durumu\n" + "\n".join([f"- {s}" for s in source_status])
        issue_url = create_github_issue(f"Günlük bülten - {today_display}", report, github_repo, github_token, repo_owner)
        send_email(f"Günlük bülten - {today_display}", report, issue_url or "")
        return

    items_repr = []
    for idx, itm in enumerate(collected_items):
        items_repr.append({
            "id": idx,
            "title": itm["title"],
            "source": itm["source"],
            "date": itm["date"],
            "summary": itm["summary"][:200]
        })

    prompt_select = f"""Aşağıda ilgi alanları ve toplanan güncel haber maddeleri yer almaktadır.
Her ilgi alanı için en ilgili olan en fazla 3 madde seç.
Toplam seçilen madde sayısı 10'u kesinlikle geçmesin.
Yalnızca sana verilen listedeki ID numaralarını kullan, kesinlikle madde uydurma.

İlgi Alanları:
{json.dumps(interest_areas, ensure_ascii=False)}

Maddeler:
{json.dumps(items_repr, ensure_ascii=False)}

ÇIKTI KURALI:
Sadece ve sadece geçerli bir JSON listesi döndür. Başka hiçbir açıklama, selamlama veya markdown tırnağı yazma.
Örnek format:
[
  {{"ilgi_alani": "örnek ilgi alanı", "maddeler": [0, 4]}}
]"""

    print("Gemini seçim yapıyor...", flush=True)
    selected_data = None
    try:
        select_resp = call_gemini(prompt_select, gemini_key, gemini_model, gemini_fallback)
        match = re.search(r'\[\s*\{.*\}\s*\]', select_resp, re.DOTALL)
        if match:
            selected_data = json.loads(match.group(0))
        else:
            selected_data = json.loads(select_resp)
    except Exception as e:
        print(f"Gemini seçim aşamasında başarısız oldu: {e}", flush=True)

    if not selected_data:
        fallback_body = f"## Gemini'ye Ulaşılamadı / Seçim Yapılamadı\n\n**Hata Detayı:** {e if 'e' in locals() else 'JSON ayrıştırılamadı.'}\n\n### Kaynak Durumu\n"
        fallback_body += "\n".join([f"- {s}" for s in source_status])
        fallback_body += "\n\n### Toplanan Başlıklar (İlk 20)\n"
        for itm in collected_items[:20]:
            fallback_body += f"- [{itm['title']}]({itm['link']}) ({itm['source']})\n"
        
        issue_url = create_github_issue(f"Gemini'ye ulaşılamadı - {today_display}", fallback_body, github_repo, github_token, repo_owner)
        send_email(f"Gemini'ye ulaşılamadı - {today_display}", fallback_body, issue_url or "")
        return

    print("Gemini kotaları için 5 saniye bekleniyor...", flush=True)
    time.sleep(5)

    all_selected_ids = set()
    for group in selected_data:
        for mid in group.get("maddeler", []):
            if isinstance(mid, int) and 0 <= mid < len(collected_items):
                all_selected_ids.add(mid)

    if not all_selected_ids:
        report = "İlgi alanlarına uygun yeni bir madde bulunamadı.\n\n### Kaynak Durumu\n" + "\n".join([f"- {s}" for s in source_status])
        issue_url = create_github_issue(f"Günlük bülten - {today_display}", report, github_repo, github_token, repo_owner)
        send_email(f"Günlük bülten - {today_display}", report, issue_url or "")
        return

    print(f"Seçilen {len(all_selected_ids)} maddenin tam içerikleri çekiliyor...", flush=True)
    contents_map = {}
    for mid in all_selected_ids:
        itm = collected_items[mid]
        print(f"İçerik çekiliyor: {itm['title'][:40]}...", flush=True)
        page_text = fetch_web_page_text(itm["link"])
        contents_map[mid] = page_text if page_text else itm["summary"]

    gemini_payload_groups = []
    for group in selected_data:
        area_name = group.get("ilgi_alani", "")
        group_items = []
        for mid in group.get("maddeler", []):
            if mid in contents_map:
                group_items.append({
                    "title": collected_items[mid]["title"],
                    "link": collected_items[mid]["link"],
                    "source": collected_items[mid]["source"],
                    "date": collected_items[mid]["date"],
                    "content": contents_map[mid]
                })
        gemini_payload_groups.append({
            "ilgi_alani": area_name,
            "maddeler": group_items
        })

    prompt_summary = f"""Sen uzman bir günlük bülten asistanısın. Aşağıda gruplanmış maddeleri ve metinlerini bulacaksın.
Senden aşağıdaki kurallara kesinlikle uyarak Türkçe bir bülten hazırlamanı istiyorum.

KURALLAR:
1. YALNIZCA sana verilen metinlere dayan, kesinlikle bilgi uydurma.
2. Başlıkları ve bağlantıları ASLA değiştirme, aynen koru.
3. Yabancı dildeki kaynakları Türkçe özetle.
4. Çıktı Markdown formatında olmalıdır.
5. Her ilgi alanı için bir ara başlık aç: ### <İlgi Alanı Adı>
6. İlgi alanının altında seçilen her madde için şu formatı kullan:
   **[Başlık](bağlantı)** [Kaynak adı] · tarih
   Altında 2-3 cümlelik net Türkçe özet yaz.
   Özetin son cümlesi kesinlikle "bu neden benim için önemli" sorusuna doğrudan cevap vermelidir.
7. İçeriği olmayan veya maddesi bulunmayan ilgi alanı için altına yalnızca şunu yaz:
   Bugün yeni bir şey yok.

Gruplanmış Veri:
{json.dumps(gemini_payload_groups, ensure_ascii=False)}
"""

    print("Gemini özet hazırlıyor...", flush=True)
    try:
        final_bulletin = call_gemini(prompt_summary, gemini_key, gemini_model, gemini_fallback)
    except Exception as e:
        final_bulletin = f"Özet hazırlanırken hata oluştu: {e}"

    status_section = "\n\n### Kaynak Durumu\n"
    status_section += f"- Kullanılan Gemini Modeli: {', '.join(used_models) if used_models else 'Bilinmiyor'}\n"
    for st in source_status:
        status_section += f"- {st}\n"

    final_issue_body = final_bulletin + status_section
    issue_title = f"Günlük bülten - {today_display}"

    issue_url = create_github_issue(issue_title, final_issue_body, github_repo, github_token, repo_owner)
    send_email(issue_title, final_bulletin, issue_url or "")
    print("İşlem tamamlandı.", flush=True)

if __name__ == "__main__":
    main()
