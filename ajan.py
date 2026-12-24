#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Akademik Literatür Tarama Ajanı
Din Eğitimi ve İlişkili Alanlar Günlük Bülten Sistemi
Tamamen Python Standart Kütüphanesi ile çalışır, harici paket gerektirmez.
"""

import os
import sys
import json
import time
import re
import smtplib
import ssl
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# ==========================================
# AYARLAR VE YAPILANDIRMA
# ==========================================
USER_AGENT = "AcademicLiteratureBot/1.0 (mailto:academic-researcher@domain.local; Religious Education Research)"
GEMINI_DEFAULT_MODEL = "gemini-2.5-flash"
GEMINI_FALLBACK_DEFAULT = "gemini-1.5-flash"

RESEARCH_CATEGORIES = [
    "Din Eğitimi",
    "Din Eğitimi Felsefesi ve Metodolojisi",
    "Eğitim Felsefesi",
    "Ahlak ve Değerler Eğitimi",
    "Dinî Gelişim ve Tecrübe",
    "Estetik, Sanat ve Eğitim"
]

SEARCH_QUERIES = [
    # Din Eğitimi
    '"din eğitimi"', '"religious education"', '"religionspädagogik"',
    '"din öğretimi"', '"religionsunterricht"',
    # Din Eğitimi Felsefesi & Metodolojisi
    '"philosophy of religious education"', '"philosophie der religionspädagogik"',
    '"din eğitimi metodolojisi"',
    # Ahlak ve Değerler Eğitimi
    '"moral education"', '"values education"', '"ahlak eğitimi"', '"değerler eğitimi"',
    # Dini Gelişim
    '"religious development"', '"religiöse entwicklung"', '"dini gelişim"'
]


# ==========================================
# YARDIMCI VE AĞ FONKSİYONLARI
# ==========================================
def get_turkey_time():
    """Türkiye yerel saatini (UTC+3) döndürür."""
    utc_now = datetime.now(timezone.utc)
    turkey_offset = timedelta(hours=3)
    return utc_now.astimezone(timezone(turkey_offset))


def http_request_json(url, headers=None, data_bytes=None, timeout=30, retries=2):
    """Güvenli ve tekrar denemeli HTTP JSON istek fonksiyonu."""
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    req = Request(url, headers=req_headers, data=data_bytes)
    
    for attempt in range(retries + 1):
        try:
            with urlopen(req, timeout=timeout) as response:
                content = response.read().decode("utf-8")
                return json.loads(content)
        except HTTPError as e:
            err_msg = f"HTTP Hatası {e.code}: {e.reason}"
            if e.code in [429, 500, 502, 503, 504] and attempt < retries:
                time.sleep(3 * (attempt + 1))
                continue
            return {"_error": err_msg, "_code": e.code}
        except URLError as e:
            if attempt < retries:
                time.sleep(3 * (attempt + 1))
                continue
            return {"_error": f"Bağlantı Hatası: {e.reason}"}
        except Exception as e:
            return {"_error": f"Beklenmeyen Hata: {str(e)}"}
    return {"_error": "Maksimum deneme aşıldı."}


def normalize_title(title):
    """Metinleri karşılaştırmak için normalize eder."""
    if not title:
        return ""
    clean = re.sub(r"[^\w\s]", "", title.lower())
    return " ".join(clean.split())


# ==========================================
# GEÇMİŞ KAYITLARI ÇEKME (GITHUB ISSUES)
# ==========================================
def fetch_previous_identifiers():
    """Daha önce raporlanmış DOI ve başlıkları GitHub Issues üzerinden okur."""
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    seen_dois = set()
    seen_titles = set()

    if not token or not repo:
        print("[Bilgi] GITHUB_TOKEN veya GITHUB_REPOSITORY bulunamadı. Tekrar arşivi okunamadı.")
        return seen_dois, seen_titles

    url = f"https://api.github.com/repos/{repo}/issues?state=all&per_page=100"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json"
    }
    
    print("[İşlem] Önceki GitHub Issue arşivi taranıyor...")
    res = http_request_json(url, headers=headers, timeout=30)
    if isinstance(res, list):
        for issue in res:
            body = issue.get("body", "")
            # DOI tespiti
            dois = re.findall(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", body)
            for d in dois:
                seen_dois.add(d.lower().strip().rstrip(".)]"))
            # Başlık tespiti (**Çalışmanın özgün adı** kalıbı)
            titles = re.findall(r"\*\*(.*?)\*\*", body)
            for t in titles:
                t_norm = normalize_title(t)
                if len(t_norm) > 15:
                    seen_titles.add(t_norm)
        print(f"[Tamamlandı] Arşivden {len(seen_dois)} DOI ve {len(seen_titles)} başlık hafızaya alındı.")
    else:
        print(f"[Uyarı] Issue arşivi okunamadı: {res.get('_error', 'Bilinmeyen Hata')}")

    return seen_dois, seen_titles


# ==========================================
# VERİ TABANI ARAMALARI
# ==========================================
def search_openalex(start_date, end_date):
    """OpenAlex API üzerinden arama yapar."""
    print("[İşlem] OpenAlex API taranıyor...")
    results = []
    base_url = "https://api.openalex.org/works"
    
    date_filter = f"from_publication_date:{start_date.strftime('%Y-%m-%d')},to_publication_date:{end_date.strftime('%Y-%m-%d')}"
    
    for query in SEARCH_QUERIES[:6]:  # Temel terimlerle sorgula
        clean_q = query.replace('"', "")
        url = f"{base_url}?search={clean_q}&filter={date_filter}&per_page=20"
        data = http_request_json(url, timeout=30)
        
        if "_error" in data:
            print(f"  [Uyarı] OpenAlex sorgu hatası ({clean_q}): {data['_error']}")
            continue
            
        works = data.get("results", [])
        for w in works:
            title = w.get("title")
            if not title:
                continue
                
            pub_year = w.get("publication_year")
            pub_date = w.get("publication_date")
            
            # Yazarlar
            authors = []
            for authorship in w.get("authorships", []):
                author_name = authorship.get("author", {}).get("display_name")
                if author_name:
                    authors.append(author_name)
                    
            # Kaynak / Dergi adı
            source = w.get("primary_location", {}).get("source", {})
            venue_name = source.get("display_name", "Belirtilmemiş") if source else "Belirtilmemiş"
            
            # Özet (Inverted index'ten metin oluşturma)
            abstract = ""
            inv_index = w.get("abstract_inverted_index")
            if inv_index:
                word_positions = []
                for word, positions in inv_index.items():
                    for pos in positions:
                        word_positions.append((pos, word))
                word_positions.sort()
                abstract = " ".join([wp[1] for wp in word_positions])
                
            doi = w.get("doi", "")
            if doi.startswith("https://doi.org/"):
                doi = doi.replace("https://doi.org/", "")
                
            landing_page = w.get("primary_location", {}).get("landing_page_url", "")
            if not landing_page and doi:
                landing_page = f"https://doi.org/{doi}"
                
            results.append({
                "source_api": "OpenAlex",
                "title": title.strip(),
                "year": str(pub_year) if pub_year else "Kayıtta bulunamadı",
                "date_str": pub_date or "",
                "authors": ", ".join(authors) if authors else "Belirtilmemiş",
                "venue": venue_name,
                "type": w.get("type", "Makale / Çalışma"),
                "language": w.get("language", "Belirtilmemiş"),
                "abstract": abstract.strip() if abstract else "Özgün özet kayıtta bulunamadı.",
                "doi": doi.strip(),
                "url": landing_page or (f"https://doi.org/{doi}" if doi else "Bağlantı bulunamadı"),
                "is_oa": w.get("open_access", {}).get("is_oa", False)
            })
            
    print(f"[Tamamlandı] OpenAlex üzerinden {len(results)} aday kayıt toplandı.")
    return results


def search_crossref(start_date, end_date):
    """Crossref API üzerinden arama yapar."""
    print("[İşlem] Crossref API taranıyor...")
    results = []
    base_url = "https://api.crossref.org/works"
    
    start_str = start_date.strftime("%Y-%m-%d")
    end_str = end_date.strftime("%Y-%m-%d")
    
    for query in SEARCH_QUERIES[:6]:
        clean_q = query.replace('"', "")
        url = f"{base_url}?query={clean_q}&filter=from-pub-date:{start_str},until-pub-date:{end_str}&rows=20"
        data = http_request_json(url, timeout=30)
        
        if "_error" in data:
            print(f"  [Uyarı] Crossref sorgu hatası ({clean_q}): {data['_error']}")
            continue
            
        items = data.get("message", {}).get("items", [])
        for item in items:
            titles = item.get("title", [])
            if not titles:
                continue
            title = titles[0]
            
            # Tarih
            pub_year = "Kayıtta bulunamadı"
            created_parts = item.get("published-print", {}).get("date-parts") or item.get("published-online", {}).get("date-parts") or item.get("created", {}).get("date-parts")
            if created_parts and created_parts[0]:
                pub_year = str(created_parts[0][0])
                
            # Yazarlar
            authors = []
            for a in item.get("author", []):
                given = a.get("given", "")
                family = a.get("family", "")
                full = f"{given} {family}".strip()
                if full:
                    authors.append(full)
                    
            container = item.get("container-title", [])
            venue = container[0] if container else item.get("publisher", "Belirtilmemiş")
            
            abstract = item.get("abstract", "")
            if abstract:
                abstract = re.sub(r"<[^>]+>", "", abstract).strip()
            else:
                abstract = "Özgün özet kayıtta bulunamadı."
                
            doi = item.get("DOI", "")
            url = item.get("URL", f"https://doi.org/{doi}" if doi else "Bağlantı bulunamadı")
            
            results.append({
                "source_api": "Crossref",
                "title": title.strip(),
                "year": pub_year,
                "date_str": pub_year,
                "authors": ", ".join(authors) if authors else "Belirtilmemiş",
                "venue": venue,
                "type": item.get("type", "journal-article"),
                "language": item.get("language", "Belirtilmemiş"),
                "abstract": abstract,
                "doi": doi.strip(),
                "url": url,
                "is_oa": False
            })
            
    print(f"[Tamamlandı] Crossref üzerinden {len(results)} aday kayıt toplandı.")
    return results


# ==========================================
# TEKİLLEŞTİRME VE FİLTRELEME
# ==========================================
def deduplicate_and_filter(raw_records, seen_dois, seen_titles, start_date, end_date):
    """
    Toplanan kayıtları tekilleştirir, 5 yıllık süre kontrolü yapar ve 
    önceki bültenlerde gönderilenleri ayıklar.
    """
    unique_records = []
    uncertain_records = []
    
    current_dois = set(seen_dois)
    current_titles = set(seen_titles)
    
    start_year = start_date.year
    end_year = end_date.year

    for r in raw_records:
        doi = r.get("doi", "").lower().strip()
        norm_t = normalize_title(r.get("title", ""))
        
        # Daha önce raporlandı mı veya liste içinde mükerrer mi?
        if doi and doi in current_dois:
            continue
        if norm_t and norm_t in current_titles:
            continue
            
        if doi:
            current_dois.add(doi)
        if norm_t:
            current_titles.add(norm_t)

        # Yıl kontrolü
        year_str = r.get("year", "")
        if year_str == "Kayıtta bulunamadı" or not year_str.isdigit():
            uncertain_records.append(r)
            continue
            
        year_int = int(year_str)
        if start_year <= year_int <= end_year:
            unique_records.append(r)
            
    return unique_records, uncertain_records


# ==========================================
# GEMINI DEĞERLENDİRME VE SINIFLANDIRMA
# ==========================================
def evaluate_with_gemini(records):
    """
    Gemini API'ye kayıtları paketler halinde göndererek akademik uygunluk,
    kategori tespiti, Türkçe açıklama ve önemi üretir.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[Hata] GEMINI_API_KEY bulunamadı. Yapay zeka değerlendirmesi atlanıyor.")
        return [], "GEMINI_API_KEY ortam değişkeni tanımlanmamış."

    model_name = os.environ.get("GEMINI_MODEL", "").strip() or GEMINI_DEFAULT_MODEL
    fallback_model = os.environ.get("GEMINI_FALLBACK_MODEL", "").strip() or GEMINI_FALLBACK_DEFAULT

    evaluated_studies = []
    batch_size = 5  # Kota koruması ve yüksek hassasiyet için 5'erli gruplar

    system_instruction = (
        "Sen din eğitimi alanında uzman bir akademisyensin. Görevin aşağıda verilen çalışmaları inceleyip "
        "din eğitimi ve ilişkili araştırma alanlarına gerçekten uygun olanları seçmektir.\n"
        "Kurallar:\n"
        "1. Din eğitimi, din öğretimi, din eğitimi felsefesi ve metodolojisi, ahlak/değerler eğitimi, dini gelişim "
        "ile doğrudan veya anlamlı bağı olan çalışmaları KABUL ET.\n"
        "2. Genel dinler tarihi, siyasi tarih, etnik kimlik, genel sosyoloji veya yalnızca kelime benzerliği olan ilgisiz çalışmaları ELE.\n"
        "3. Kabul edilen çalışmalar için şu kategorilerden BİRİNİ ata:\n"
        "   - 'Din Eğitimi'\n"
        "   - 'Din Eğitimi Felsefesi ve Metodolojisi'\n"
        "   - 'Eğitim Felsefesi'\n"
        "   - 'Ahlak ve Değerler Eğitimi'\n"
        "   - 'Dinî Gelişim ve Tecrübe'\n"
        "   - 'Estetik, Sanat ve Eğitim'\n"
        "4. Türkçe Açıklama: Sadece verilen özete dayanarak 3-5 cümle ile amacını, yöntemini ve bulgusunu açıkla.\n"
        "5. Önemi: Din eğitimi araştırmaları ve uygulaması açısından değerini 1-2 cümleyle açıkla.\n"
        "6. Yalnızca JSON formatında yanıt ver. Biçim: {\"results\": [{\"id\": 0, \"is_relevant\": true/false, "
        "\"category\": \"Kategori Adı\", \"tr_explanation\": \"...\", \"importance\": \"...\"}]}"
    )

    for i in range(0, len(records), batch_size):
        batch = records[i:i + batch_size]
        items_payload = []
        for idx, item in enumerate(batch):
            items_payload.append({
                "id": idx,
                "title": item["title"],
                "year": item["year"],
                "venue": item["venue"],
                "type": item["type"],
                "abstract": item["abstract"][:800]
            })

        prompt = f"{system_instruction}\n\nİncelenecek Çalışmalar:\n{json.dumps(items_payload, ensure_ascii=False)}"
        req_body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")

        data = None
        used_model = model_name
        # Ana modeli dene
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
        res = http_request_json(url, headers=headers, data_bytes=req_body, timeout=180)

        if "_error" in res:
            print(f"[Uyarı] {model_name} hata verdi ({res['_error']}). Yedek model deneniyor: {fallback_model}")
            used_model = fallback_model
            url_fb = f"https://generativelanguage.googleapis.com/v1beta/models/{fallback_model}:generateContent"
            res = http_request_json(url_fb, headers=headers, data_bytes=req_body, timeout=180)

        if "_error" in res:
            print(f"[Hata] Gemini API çağrısı başarısız: {res['_error']}")
            continue

        try:
            raw_text = res["candidates"][0]["content"]["parts"][0]["text"]
            # Kod blokları (markdown) temizliği
            cleaned_text = re.sub(r"```json\s*", "", raw_text)
            cleaned_text = re.sub(r"```\s*", "", cleaned_text).strip()
            parsed = json.loads(cleaned_text)
            
            for eval_res in parsed.get("results", []):
                idx = eval_res.get("id")
                if idx is not None and idx < len(batch) and eval_res.get("is_relevant", False):
                    original_record = batch[idx].copy()
                    original_record["gemini_category"] = eval_res.get("category", "Din Eğitimi")
                    original_record["tr_explanation"] = eval_res.get("tr_explanation", "Açıklama hazırlanırken özet bilgisi bulunamadı.")
                    original_record["importance"] = eval_res.get("importance", "Din eğitimi literatürü açısından önem taşımaktadır.")
                    evaluated_studies.append(original_record)
        except Exception as e:
            print(f"[Hata] Gemini yanıtı ayrıştırılamadı: {str(e)}")

        time.sleep(2)  # Kota koruma beklemesi

    return evaluated_studies, "Başarılı"


# ==========================================
# RAPOR OLUŞTURMA (METİN VE HTML)
# ==========================================
def build_report_contents(evaluated_studies, uncertain_records, stats, start_date, end_date):
    """Hem Markdown/Düz Metin hem de zengin HTML rapor içeriğini üretir."""
    date_str = end_date.strftime("%d.%m.%Y")
    period_str = f"{start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')}"
    
    # 1. MARKDOWN / DÜZ METİN RAPORU
    md = []
    md.append(f"# Günlük Akademik Literatür Raporu")
    md.append(f"- **Rapor tarihi:** {date_str}")
    md.append(f"- **Tarama dönemi:** {period_str}")
    md.append(f"- **Tarama dilleri:** Türkçe, İngilizce, Almanca")
    md.append(f"- **Toplanan aday kayıt sayısı:** {stats['total_collected']}")
    md.append(f"- **İlgili bulunan çalışma sayısı:** {len(evaluated_studies)}\n")

    # Kategori bazlı listeleme
    studies_by_cat = {cat: [] for cat in RESEARCH_CATEGORIES}
    for study in evaluated_studies:
        cat = study.get("gemini_category", "Din Eğitimi")
        if cat in studies_by_cat:
            studies_by_cat[cat].append(study)
        else:
            studies_by_cat["Din Eğitimi"].append(study)

    for cat_name in RESEARCH_CATEGORIES:
        md.append(f"### {cat_name}\n")
        items = studies_by_cat[cat_name]
        if not items:
            md.append("Bu alanda son 24 saatte yeni uygun çalışma bulunamadı.\n")
            continue
            
        for s in items:
            md.append(f"**{s['title']}**\n")
            md.append(f"- **Yazar:** {s['authors']}")
            md.append(f"- **Yayın yılı:** {s['year']}")
            md.append(f"- **Dergi / yayın:** {s['venue']}")
            md.append(f"- **Yayın türü:** {s['type']}")
            md.append(f"- **Dil:** {s['language']}")
            md.append(f"- **DOI:** {s['doi'] or 'Belirtilmemiş'}")
            md.append(f"- **Erişim bağlantısı:** {s['url']}\n")
            md.append("**Özgün özet:**")
            md.append(f"{s['abstract']}\n")
            md.append("**Türkçe açıklama:**")
            md.append(f"{s['tr_explanation']}\n")
            md.append("**Din eğitimi açısından önemi:**")
            md.append(f"{s['importance']}\n")
            md.append("---\n")

    # Sonuç Ekleri
    md.append("### Kaynak durumu")
    for api_name, count in stats.get("api_counts", {}).items():
        md.append(f"- {api_name}: {count} aday kayıt sorgulandı.")
    md.append("")

    md.append("### Eksik bibliyografik bilgiler")
    missing_count = sum(1 for s in evaluated_studies if s['authors'] == "Belirtilmemiş" or "bulunamadı" in s['abstract'])
    md.append(f"- Seçilen çalışmalar içinde yazarı veya özeti eksik olan kayıt sayısı: {missing_count}")
    if uncertain_records:
        md.append(f"- Yayın yılı kesin tespit edilemediği için doğrulanmış listeye alınmayan kayıt sayısı: {len(uncertain_records)}")
    md.append("")

    md.append("### Erişim kısıtları")
    closed_count = sum(1 for s in evaluated_studies if not s.get('is_oa', False))
    md.append(f"- Açık erişim doğrulaması bulunmayan (kapalı/ücretli olabilecek) yayın sayısı: {closed_count}")
    md.append("- Tam metnine doğrudan ulaşılamayan çalışmalar bibliyografik verileri ve özetleri üzerinden değerlendirilmiştir.\n")

    markdown_report = "\n".join(md)

    # 2. HTML RAPORU
    html = f"""
    <!DOCTYPE html>
    <html lang="tr">
    <head>
      <meta charset="utf-8">
      <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; line-height: 1.6; color: #333; max-width: 850px; margin: 0 auto; padding: 20px; }}
        h1 {{ color: #1a365d; border-bottom: 2px solid #2b6cb0; padding-bottom: 8px; font-size: 22px; }}
        h2 {{ color: #2b6cb0; font-size: 18px; margin-top: 30px; border-bottom: 1px solid #e2e8f0; padding-bottom: 5px; }}
        h3 {{ color: #2d3748; font-size: 16px; margin-top: 20px; }}
        .study-card {{ background-color: #f8fafc; border-left: 4px solid #3182ce; padding: 15px; margin-bottom: 20px; border-radius: 0 6px 6px 0; }}
        .study-title {{ font-size: 16px; font-weight: bold; color: #1a202c; margin-bottom: 8px; }}
        .meta-list {{ list-style-type: none; padding-left: 0; font-size: 14px; margin: 8px 0; }}
        .meta-list li {{ margin-bottom: 4px; }}
        .section-box {{ background: #edf2f7; padding: 10px 12px; border-radius: 4px; font-size: 14px; margin-top: 8px; }}
        .badge {{ display: inline-block; padding: 2px 8px; font-size: 12px; border-radius: 4px; background: #e2e8f0; color: #4a5568; }}
        a {{ color: #3182ce; text-decoration: none; word-break: break-all; }}
        a:hover {{ text-decoration: underline; }}
      </style>
    </head>
    <body>
      <h1>Günlük Din Eğitimi Akademik Literatür Raporu</h1>
      <p>
        <strong>Rapor Tarihi:</strong> {date_str} | 
        <strong>Dönem:</strong> {period_str} | 
        <strong>Toplanan Aday:</strong> {stats['total_collected']} | 
        <strong>İlgili Çalışma:</strong> {len(evaluated_studies)}
      </p>
    """

    for cat_name in RESEARCH_CATEGORIES:
        items = studies_by_cat[cat_name]
        html += f"<h2>{cat_name}</h2>"
        if not items:
            html += "<p><em>Bu alanda son 24 saatte yeni uygun çalışma bulunamadı.</em></p>"
            continue

        for s in items:
            html += f"""
            <div class="study-card">
              <div class="study-title">{s['title']}</div>
              <ul class="meta-list">
                <li><strong>Yazar:</strong> {s['authors']}</li>
                <li><strong>Yayın Yılı:</strong> {s['year']} | <strong>Tür:</strong> {s['type']} | <strong>Dil:</strong> {s['language']}</li>
                <li><strong>Yayın Yeri / Dergi:</strong> {s['venue']}</li>
                <li><strong>DOI:</strong> {s['doi'] or 'Belirtilmemiş'}</li>
                <li><strong>Erişim Bağlantısı:</strong> <a href="{s['url']}" target="_blank">{s['url']}</a></li>
              </ul>
              <div class="section-box"><strong>Özgün Özet:</strong><br>{s['abstract']}</div>
              <div class="section-box" style="background:#ebf8ff; border-left: 3px solid #3182ce;">
                <strong>Türkçe Açıklama:</strong><br>{s['tr_explanation']}
              </div>
              <div class="section-box" style="background:#f0fff4; border-left: 3px solid #38a169;">
                <strong>Din Eğitimi Açısından Önemi:</strong><br>{s['importance']}
              </div>
            </div>
            """

    html += f"""
      <h2>Kaynak ve Doğrulama Durumu</h2>
      <p><strong>API Taramaları:</strong> OpenAlex ({stats['api_counts'].get('OpenAlex', 0)} kayıt), Crossref ({stats['api_counts'].get('Crossref', 0)} kayıt).</p>
      <p><strong>Yayın Yılı Kesinleşmeyen Kayıtlar:</strong> {len(uncertain_records)} adet kayıt incelenmiş ve doğrulanmış listeye dahil edilmemiştir.</p>
      <p><em>Not: Bu bülten GitHub Actions üzerinden otomatik taranmış ve Gemini yapay zekası ile akademik kriterlere göre sınıflandırılmıştır.</em></p>
    </body>
    </html>
    """

    return markdown_report, html


# ==========================================
# E-POSTA VE GITHUB ISSUE GÖNDERİMİ
# ==========================================
def send_email_report(subject, text_content, html_content):
    """Gmail SSL üzerinden hem metin hem HTML içeren raporu gönderir."""
    gmail_user = os.environ.get("GMAIL_ADDRESS", "").strip()
    gmail_pwd = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()

    if not gmail_user or not gmail_pwd:
        print("[Bilgi] GMAIL_ADDRESS veya GMAIL_APP_PASSWORD eksik. E-posta adımı atlanıyor.")
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_user
    msg["To"] = gmail_user

    part1 = MIMEText(text_content, "plain", "utf-8")
    part2 = MIMEText(html_content, "html", "utf-8")
    msg.attach(part1)
    msg.attach(part2)

    try:
        context = ssl.create_default_context()
        print("[İşlem] Gmail SMTP (Port 465 SSL) üzerinden e-posta gönderiliyor...")
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context, timeout=30) as server:
            server.login(gmail_user, gmail_pwd)
            server.sendmail(gmail_user, [gmail_user], msg.as_string())
        print("[Tamamlandı] E-posta başarıyla iletildi.")
        return True
    except Exception as e:
        print(f"[Hata] E-posta gönderilemedi: {str(e)}")
        return False


def create_github_issue(title, body_text):
    """Raporu GitHub repository üzerinde kalıcı arşiv olarak yeni bir Issue olarak açar."""
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()

    if not token or not repo:
        print("[Uyarı] GITHUB_TOKEN veya GITHUB_REPOSITORY tanımlanmadığı için Issue oluşturulamadı.")
        return False

    url = f"https://api.github.com/repos/{repo}/issues"
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
        "Content-Type": "application/json"
    }
    payload = json.dumps({"title": title, "body": body_text}).encode("utf-8")

    print("[İşlem] GitHub Issue arşivi kaydediliyor...")
    res = http_request_json(url, headers=headers, data_bytes=payload, timeout=30)
    if "_error" not in res and "html_url" in res:
        print(f"[Tamamlandı] GitHub Issue oluşturuldu: {res['html_url']}")
        return True
    else:
        print(f"[Hata] Issue açılamadı: {res.get('_error', 'Bilinmeyen API Hatası')}")
        return False


# ==========================================
# ANA ÇALIŞTIRMA AKIŞI
# ==========================================
def main():
    print("==================================================")
    print("DİN EĞİTİMİ AKADEMİK LİTERATÜR AJANI BAŞLATILDI")
    print("==================================================")

    now_tr = get_turkey_time()
    try:
        start_date = now_tr.replace(year=now_tr.year - 5)
    except ValueError:
        start_date = now_tr - timedelta(days=5 * 365.25)
        
    date_str = now_tr.strftime("%d.%m.%Y")
    print(f"[Zaman] Türkiye Saati: {now_tr.strftime('%d.%m.%Y %H:%M:%S')}")
    print(f"[Dönem] {start_date.strftime('%d.%m.%Y')} - {date_str} (Son 5 Yıl)")

    # 1. Önceki raporlanan kayıtları al
    seen_dois, seen_titles = fetch_previous_identifiers()

    # 2. Gerçek akademik kaynakları tara
    raw_records = []
    stats = {"api_counts": {}, "total_collected": 0}

    openalex_records = search_openalex(start_date, now_tr)
    stats["api_counts"]["OpenAlex"] = len(openalex_records)
    raw_records.extend(openalex_records)

    crossref_records = search_crossref(start_date, now_tr)
    stats["api_counts"]["Crossref"] = len(crossref_records)
    raw_records.extend(crossref_records)

    stats["total_collected"] = len(raw_records)
    print(f"[Toplam] Toplanan toplam ham aday kayıt: {len(raw_records)}")

    # 3. Tekilleştirme ve tarih kontrolü
    unique_records, uncertain_records = deduplicate_and_filter(
        raw_records, seen_dois, seen_titles, start_date, now_tr
    )
    print(f"[Filtre] Tekil ve doğrulanmış aday sayısı: {len(unique_records)}")
    print(f"[Filtre] Yılı kesin olmayan belirsiz kayıt sayısı: {len(uncertain_records)}")

    # 4. Gemini ile değerlendir ve sınıflandır
    print("[İşlem] Gemini yapay zeka değerlendirmesi başlatılıyor...")
    evaluated_studies, gemini_status = evaluate_with_gemini(unique_records)
    print(f"[Tamamlandı] Kriterlere uygun bulunan akademik çalışma sayısı: {len(evaluated_studies)}")

    # 5. Raporları hazırla
    md_report, html_report = build_report_contents(
        evaluated_studies, uncertain_records, stats, start_date, now_tr
    )

    issue_title = f"Din Eğitimi Literatür Raporu – {date_str}"
    email_subject = f"Günlük Din Eğitimi Akademik Literatür Raporu – {date_str}"

    # 6. E-posta Gönder (Hata olsa da akışı kesmez)
    send_email_report(email_subject, md_report, html_report)

    # 7. GitHub Issue Aç (Kalıcı arşiv)
    create_github_issue(issue_title, md_report)

    print("==================================================")
    print("AJAN GÜNLÜK ÇALIŞMASINI BAŞARIYLA TAMAMLADI.")
    print("==================================================")


if __name__ == "__main__":
    main()
