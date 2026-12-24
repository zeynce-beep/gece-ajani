import os, re, json, time, html, smtplib, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

TZ_TR = timezone(timedelta(hours=3))
UA = "AcademicLiteratureAgent/3.0"
source_status, used_models = [], []
SEARCH_TERMS = [
    "din eğitimi", "din eğitimi bilimi", "din öğretimi", "din eğitimi felsefesi",
    "din eğitimi metodolojisi", "eğitim felsefesi din eğitimi",
    "religious education", "religious instruction", "philosophy of religious education",
    "methodology of religious education", "religious education research methods",
    "religious education epistemology", "religious education hermeneutics",
    "religious education moral education", "religious education values education",
    "religious development education", "Religionspädagogik", "Religionsunterricht",
    "Philosophie der Religionspädagogik", "Methodologie der Religionspädagogik",
    "Forschungsmethoden Religionspädagogik", "Religionspädagogik Moralerziehung",
    "Religionspädagogik Werteerziehung", "religiöse Entwicklung Religionspädagogik"
]
BASE_SCOPE = "Din eğitimi bilimi, din öğretimi ve dinî öğrenme; din eğitimi felsefesi, yaklaşımları, metodolojisi ve araştırma yöntemleri; epistemolojik, ontolojik ve hermeneutik temeller; eğitim felsefesi; din eğitimiyle açık ilişkili ahlak, değerler, karakter eğitimi, dinî gelişim, dinî tecrübe, dinî kimlik, dinî sosyalleşme, estetik ve sanat eğitimi. Ahlak, değerler, gelişim, estetik veya genel eğitim felsefesi üzerine her çalışma otomatik olarak ilgili değildir; din eğitimiyle açık bağ aranır."

def load_interests():
    path = "ilgi_alanlari.txt"
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip() and not line.lstrip().startswith("#") and not line.strip().startswith("[")]

def get_scope():
    topics = load_interests()
    return BASE_SCOPE + ("\nDosyada tanımlı izleme başlıkları: " + "; ".join(topics) if topics else "")

def fetch_json(url, timeout=45):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r: return json.loads(r.read().decode("utf-8"))

def clean(v):
    v = html.unescape(str(v or "")); v = re.sub(r"<[^>]+>", " ", v)
    return re.sub(r"\s+", " ", v).strip()

def doi_clean(doi):
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", str(doi or "").strip(), flags=re.I)
    return re.sub(r"^doi:\s*", "", doi, flags=re.I).lower()

def item(title, authors="", year="", publication="", doi="", url="", abstract="", source="", kind="", language="", oa="Bilinmiyor"):
    doi = doi_clean(doi)
    return {"title":clean(title),"authors":clean(authors),"year":str(year or ""),"publication":clean(publication),
            "doi":doi,"link":"https://doi.org/"+doi if doi else clean(url),"abstract":clean(abstract),
            "source":source,"kind":clean(kind),"language":clean(language),"oa":oa}

def abstract_openalex(index):
    if not isinstance(index, dict): return ""
    pairs=[]
    for word, positions in index.items():
        for pos in positions: pairs.append((pos,word))
    return " ".join(w for _,w in sorted(pairs))

def search_openalex(q, since, until):
    out=[]; params={"search":q,"filter":f"from_publication_date:{since},to_publication_date:{until}","per-page":50,"mailto":os.getenv("GMAIL_ADDRESS","")}
    try:
        data=fetch_json("https://api.openalex.org/works?"+urllib.parse.urlencode(params))
        for x in data.get("results",[]):
            loc=x.get("primary_location") or {}; src=loc.get("source") or {}; oa=x.get("open_access") or {}
            authors=[a.get("author",{}).get("display_name","") for a in x.get("authorships",[])]
            if x.get("display_name"):
                out.append(item(x["display_name"],", ".join(a for a in authors if a),x.get("publication_year"),src.get("display_name"),x.get("doi"),x.get("id"),abstract_openalex(x.get("abstract_inverted_index")),"OpenAlex",x.get("type"),x.get("language"),"Açık erişim kaydı var" if oa.get("is_oa") else "Açık erişim kaydı bulunamadı"))
        source_status.append(f"OpenAlex / {q}: {len(out)} kayıt")
    except Exception as e: source_status.append(f"OpenAlex / {q}: Hata: {str(e)[:160]}")
    return out

def search_crossref(q, since, until):
    out=[]; params={"query.bibliographic":q,"filter":f"from-pub-date:{since},until-pub-date:{until}","rows":50,
    "select":"DOI,title,author,published,published-print,published-online,created,container-title,URL,abstract,type,language","mailto":os.getenv("GMAIL_ADDRESS","")}
    try:
        data=fetch_json("https://api.crossref.org/works?"+urllib.parse.urlencode(params))
        for x in data.get("message",{}).get("items",[]):
            titles=x.get("title") or []
            if not titles: continue
            authors=[" ".join(z for z in [a.get("given",""),a.get("family","")] if z) for a in x.get("author",[])]
            dp=(x.get("published",{}).get("date-parts") or x.get("published-print",{}).get("date-parts") or x.get("published-online",{}).get("date-parts") or x.get("created",{}).get("date-parts") or [[]])
            year=dp[0][0] if dp and dp[0] else ""; pubs=x.get("container-title") or []
            out.append(item(titles[0],", ".join(a for a in authors if a),year,pubs[0] if pubs else "",x.get("DOI"),x.get("URL"),x.get("abstract"),"Crossref",x.get("type"),x.get("language"),"Açık erişim durumu ayrıca doğrulanmadı"))
        source_status.append(f"Crossref / {q}: {len(out)} kayıt")
    except Exception as e: source_status.append(f"Crossref / {q}: Hata: {str(e)[:160]}")
    return out

def key(x):
    if x["doi"]: return "doi:"+x["doi"]
    if x["link"]: return "url:"+x["link"].rstrip("/").lower()
    return "title:"+re.sub(r"[^a-z0-9ğüşöçıİ]","",x["title"].lower())

def previous_keys(repo, token):
    seen=set()
    if not repo or not token: return seen
    headers={"Authorization":f"Bearer {token}","Accept":"application/vnd.github+json","User-Agent":UA}
    for page in range(1,6):
        try:
            req=urllib.request.Request(f"https://api.github.com/repos/{repo}/issues?state=all&per_page=100&page={page}",headers=headers)
            with urllib.request.urlopen(req,timeout=30) as r: issues=json.loads(r.read().decode())
            if not issues: break
            for issue in issues:
                body=issue.get("body") or ""
                for d in re.findall(r"(?:doi\.org/|DOI:\s*)(10\.\d{4,9}/[-._;()/:A-Z0-9]+)",body,re.I): seen.add("doi:"+doi_clean(d))
                for u in re.findall(r"https?://[^\s\)\]>]+",body): seen.add("url:"+u.rstrip("/").lower())
        except Exception as e: source_status.append("Önceki raporlar okunamadı: "+str(e)[:120]); break
    return seen

def gemini(prompt, api_key, model):
    url=f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload={"contents":[{"parts":[{"text":prompt}]}],"generationConfig":{"temperature":0.1}}
    req=urllib.request.Request(url,data=json.dumps(payload,ensure_ascii=False).encode(),headers={"x-goog-api-key":api_key,"Content-Type":"application/json"},method="POST")
    try:
        with urllib.request.urlopen(req,timeout=180) as r: data=json.loads(r.read().decode())
        answer="".join(p.get("text","") for p in data.get("candidates",[{}])[0].get("content",{}).get("parts",[]))
        if answer and model not in used_models: used_models.append(model)
        return answer
    except Exception as e:
    print(f"GEMINI GERÇEK HATA: {model} - {str(e)}")
    source_status.append(f"Gemini {model} hatası: {str(e)[:300]}")
    return ""
def parse_array(raw):
    raw=re.sub(r"^```(?:json)?\s*|\s*```$","",(raw or "").strip())
    try:
        x=json.loads(raw); return x if isinstance(x,list) else []
    except Exception:
        m=re.search(r"\[\s*\{.*\}\s*\]",raw,re.S)
        if m:
            try: return json.loads(m.group())
            except Exception: pass
    return []

def relevance_and_summary(items, api_key, model):
    kept=[]
    for start in range(0,len(items),8):
        batch=items[start:start+8]
        payload=[{"id":i,"title":x["title"],"abstract":x["abstract"][:3000],"publication":x["publication"],"authors":x["authors"],"year":x["year"],"type":x["kind"]} for i,x in enumerate(batch)]
        prompt=f'''Sen titiz bir akademik literatür tarama uzmanısın. Kapsam: {get_scope()}
Yalnızca din eğitimiyle açık ve anlamlı ilişkisi bulunan araştırmaları kabul et.
Genel dinler tarihi, siyaset, etnik kimlik, kültür tarihi, yalnızca dinî kurumları anlatan tarih çalışmaları ve din eğitimiyle bağı gösterilmeyen genel ahlak/eğitim çalışmaları reddedilsin.
Başlıkta tek bir anahtar kelimenin geçmesi yeterli değildir. Özet varsa Türkçe açıklamayı yalnızca özetin desteklediği bilgilerden üret. Özet yoksa summary boş olsun; içerik uydurma. Belirsiz kaydı reddet. Kitap tanıtımı, editoryal ve duyuru türlerini reddet.
Sadece JSON dizisi döndür: [{{"id":0,"decision":"relevant","confidence":"high","category":"...","reason":"...","summary":"özete dayalı Türkçe 2-3 cümle","keywords":["..." ]}}]
Yalnızca relevant ve high/medium kabul edilir. Kayıtlar: {json.dumps(payload,ensure_ascii=False)}'''
        result={v.get("id"):v for v in parse_array(gemini(prompt,api_key,model)) if isinstance(v,dict)}
        for i,x in enumerate(batch):
            v=result.get(i,{})
            if v.get("decision")=="relevant" and v.get("confidence") in ("high","medium"):
                x["category"]=clean(v.get("category")); x["reason"]=clean(v.get("reason")); x["summary"]=clean(v.get("summary")); x["keywords"]=v.get("keywords",[]) if isinstance(v.get("keywords"),list) else []; kept.append(x)
            else: source_status.append("Filtre dışı: "+x["title"][:110])
        time.sleep(2)
    source_status.append(f"İlgililik filtresi: {len(items)} adaydan {len(kept)} kayıt kabul edildi.")
    return kept

def send_email(subject, body):
    user=os.getenv("GMAIL_ADDRESS"); password=os.getenv("GMAIL_APP_PASSWORD","").replace(" ","")
    if not user or not password: raise RuntimeError("Gmail bilgileri eksik; e-posta gönderilemedi.")
    msg=MIMEMultipart("alternative"); msg["Subject"]=subject; msg["From"]=user; msg["To"]=user
    msg.attach(MIMEText(body,"plain","utf-8")); msg.attach(MIMEText("<html><body>"+html.escape(body).replace("\n","<br>")+"</body></html>","html","utf-8"))
    with smtplib.SMTP_SSL("smtp.gmail.com",465,timeout=30) as server: server.login(user,password); server.sendmail(user,[user],msg.as_string())
    print("E-posta gönderildi.")

def create_issue(title,body,repo,token):
    if not repo or not token: return None
    req=urllib.request.Request(f"https://api.github.com/repos/{repo}/issues",data=json.dumps({"title":title,"body":body}).encode(),method="POST",headers={"Authorization":f"Bearer {token}","Accept":"application/vnd.github+json","User-Agent":UA,"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=30) as r: return json.loads(r.read().decode()).get("html_url")
    except Exception as e: source_status.append("GitHub Issue oluşturulamadı: "+str(e)[:150]); return None

def build_report(items,today,since,until,candidates):
    lines=["# Son 5 Yılın Din Eğitimi Literatürü",f"Rapor tarihi: {today}",f"Yayın dönemi: {since} – {until}","Diller: Türkçe, İngilizce, Almanca",f"Yeni aday kayıt: {candidates}",f"İlgili bulunan çalışma: {len(items)}","","Not: Özet ve bibliyografik bilgiler veri tabanlarında mevcut olduğu ölçüde aktarılır. Eksik bilgi tahmin edilmez.",""]
    if not items: lines.append("Bu taramada ölçütleri karşılayan yeni çalışma bulunamadı.")
    for n,x in enumerate(items,1):
        lines += [f"## {n}. {x['title']}",""]
        for label,value in [("Yazar(lar)",x["authors"] or "Kayıtta bulunamadı"),("Yayın yılı",x["year"] or "Kayıtta bulunamadı"),("Dergi / yayın",x["publication"] or "Kayıtta bulunamadı"),("Yayın türü",x["kind"] or "Kayıtta bulunamadı"),("Dil",x["language"] or "Kayıtta bulunamadı"),("Konu sınıfı",x.get("category") or "Belirlenemedi"),("DOI",("https://doi.org/"+x["doi"]) if x["doi"] else "Bulunamadı"),("Bağlantı",x["link"] or "Bulunamadı"),("Kaynak",x["source"]),("Erişim",x["oa"])]: lines.append(f"**{label}:** {value}")
        lines += ["", "**İlgililik gerekçesi:** "+(x.get("reason") or "İlgili olarak sınıflandırıldı."),""]
        lines += ["**Yayındaki özgün özet:**",x["abstract"][:3500] if x["abstract"] else "Veri tabanında özet bulunamadı.",""]
        lines += ["**Türkçe kısa açıklama (özete dayalı):**",x.get("summary") or "Özet bulunmadığı için içerik açıklaması üretilmedi."]
        if x.get("keywords"): lines.append("**Anahtar kelimeler:** "+", ".join(clean(k) for k in x["keywords"][:8]))
        lines += ["","---",""]
    lines += ["## Kaynakların çalışma durumu",""]+["- "+s for s in source_status]
    if used_models: lines += ["","Kullanılan Gemini modeli: "+", ".join(used_models)]
    return "\n".join(lines)

def main():
    now=datetime.now(TZ_TR); today=now.strftime("%d.%m.%Y"); until=now.strftime("%Y-%m-%d"); since=(now-timedelta(days=365*5+2)).strftime("%Y-%m-%d")
    repo=os.getenv("GITHUB_REPOSITORY",""); token=os.getenv("GITHUB_TOKEN",""); api_key=os.getenv("GEMINI_API_KEY","")
    model=os.getenv("GEMINI_MODEL","gemini-2.5-flash"); fallback=os.getenv("GEMINI_FALLBACK_MODEL","")
    candidates=[]
    for term in SEARCH_TERMS:
        print("Taranıyor:",term); candidates += search_openalex(term,since,until); candidates += search_crossref(term,since,until); time.sleep(1)
    unique=[]; seen_keys=set()
    for x in candidates:
        k=key(x)
        if k not in seen_keys: seen_keys.add(k); unique.append(x)
    # Beş yıllık tarih filtresi API tarafında uygulanır; yıl bilgisi eksikse kayıt korunur.
    min_year=int(since[:4]); max_year=int(until[:4]); recent=[]
    for x in unique:
        try:
            y=int(x["year"])
            if min_year <= y <= max_year: recent.append(x)
        except Exception: recent.append(x)
    archived=previous_keys(repo,token); fresh=[x for x in recent if key(x) not in archived][:250]
    print(f"{len(fresh)} yeni aday kayıt.")
    if not api_key: raise RuntimeError("GEMINI_API_KEY eksik; rapor gönderilmedi.")
    probe=gemini('Yalnızca {"ok":true} döndür.',api_key,model)
    if not probe and fallback: model=fallback; probe=gemini('Yalnızca {"ok":true} döndür.',api_key,model)
    if not probe: raise RuntimeError("Gemini yanıt vermedi; e-posta gönderilmedi.")
    accepted=relevance_and_summary(fresh,api_key,model)
    report=build_report(accepted,today,since,until,len(fresh)); title=f"Din Eğitimi Literatür Taraması - {today}"
    issue=create_issue(title,report,repo,token)
    if issue: report += "\n\nGitHub arşiv bağlantısı: "+issue
    send_email(title,report); print("Literatür taraması tamamlandı.")

if __name__ == "__main__": main()
