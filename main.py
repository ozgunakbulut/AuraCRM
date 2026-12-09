from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from typing import Optional
import requests
import os
import secrets
from dotenv import load_dotenv
from datetime import datetime, timezone

load_dotenv()
HUBSPOT_API_KEY = os.getenv("HUBSPOT_API_KEY")
WEBHOOK_SECRET_KEY = os.getenv("WEBHOOK_SECRET")

app = FastAPI(title="AuraCRM - Misafir Deneyim Ara Katmanı")

class GuestReservationPayload(BaseModel):
    isim: str
    soyisim: str
    eposta: str
    oda_tercihi: Optional[str] = None
    ozel_gun: Optional[str] = None

class GuestUpdatePayload(BaseModel):
    isim: Optional[str] = None
    soyisim: Optional[str] = None
    eposta: Optional[str] = None
    oda_tercihi: Optional[str] = None
    ozel_gun: Optional[str] = None

def build_hubspot_headers() -> dict:
    return {
        "Authorization": f"Bearer {HUBSPOT_API_KEY}",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }

@app.get("/")
def health_check():
    return {"mesaj": "AuraCRM API Çalışıyor"}

@app.post("/webhook/rezervasyon")
def handle_reservation_webhook(
    payload: GuestReservationPayload,
    x_webhook_secret: str = Header(None, description="Rezervasyon sistemi güvenlik anahtarı")
):
    if not WEBHOOK_SECRET_KEY:
        raise HTTPException(status_code=500, detail="Sunucu yapılandırma hatası: WEBHOOK_SECRET tanımlı değil.")
    
    if not x_webhook_secret or not secrets.compare_digest(x_webhook_secret, WEBHOOK_SECRET_KEY):
        print(f"UYARI: Yetkisiz webhook erişim denemesi reddedildi! ({payload.eposta})")
        raise HTTPException(status_code=401, detail="Yetkisiz erişim: Geçersiz veya eksik X-Webhook-Secret anahtarı.")

    print(f"\n--- YENİ REZERVASYON: {payload.isim.upper()} {payload.soyisim.upper()} ---")
    request_headers = build_hubspot_headers()
    
    contacts_search_url = "https://api.hubapi.com/crm/v3/objects/contacts/search"
    duplicate_check_query = {
        "filterGroups": [
            {
                "filters": [
                    {
                        "propertyName": "email",
                        "operator": "EQ",
                        "value": payload.eposta
                    }
                ]
            }
        ],
        "properties": ["firstname", "lastname", "email", "oda_tercihi", "ozel_gun"]
    }

    search_response = requests.post(contacts_search_url, json=duplicate_check_query, headers=request_headers)
    matched_contacts = search_response.json().get("results", []) if search_response.status_code == 200 else []

    contact_properties = {
        "properties": {
            "email": payload.eposta,
            "firstname": payload.isim,
            "lastname": payload.soyisim,
            "oda_tercihi": payload.oda_tercihi or "",
            "ozel_gun": payload.ozel_gun or ""
        }
    }

    if matched_contacts:
        contact_id = matched_contacts[0]["id"]
        contact_update_url = f"https://api.hubapi.com/crm/v3/objects/contacts/{contact_id}"
        upsert_response = requests.patch(contact_update_url, json=contact_properties, headers=request_headers)
        operation_status = "güncellendi (mevcut misafir)"
    else:
        contacts_create_url = "https://api.hubapi.com/crm/v3/objects/contacts"
        upsert_response = requests.post(contacts_create_url, json=contact_properties, headers=request_headers)
        operation_status = "oluşturuldu (yeni misafir)"
    
    if upsert_response.status_code in [200, 201]:
        if not matched_contacts:
            contact_id = upsert_response.json()["id"]
        print(f"BAŞARILI: Misafir kaydı {operation_status} -> ID: {contact_id}")

        current_timestamp = datetime.now(timezone.utc).isoformat()
        tasks_endpoint_url = "https://api.hubapi.com/crm/v3/objects/tasks"
        triggered_tasks = []
        
        if payload.ozel_gun:
            special_occasion_task = {
                "properties": {
                    "hs_task_subject": "VIP İkram: Özel Gün Kutlaması",
                    "hs_task_body": f"Misafirin özel günü ({payload.ozel_gun}). Odaya şarap, meyve sepeti ve tebrik kartı bırakılmalı.",
                    "hs_task_status": "WAITING",
                    "hs_task_priority": "HIGH",
                    "hs_timestamp": current_timestamp
                },
                "associations": [{"to": {"id": contact_id}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 204}]}]
            }
            occasion_response = requests.post(tasks_endpoint_url, json=special_occasion_task, headers=request_headers)
            if occasion_response.status_code in [200, 201]:
                triggered_tasks.append("VIP İkram: Özel Gün Kutlaması")
                print(" -> BAŞARILI: KURAL 1 (Özel gün) görevi atandı.")
            else:
                print(f" -> GÖREV 1 OLUŞTURMA HATASI: {occasion_response.text}")

        if payload.oda_tercihi:
            normalized_preference = payload.oda_tercihi.replace("İ", "i").replace("I", "ı").lower()

            negation_phrases = ["alerjim yok", "alerji yok", "alerjisi yok", "no allergy", "no allergies"]
            has_negation = any(phrase in normalized_preference for phrase in negation_phrases)

            room_allergen_keywords = [
                "alerji", "alerjik", "allergy", "allergic", "hipoalerjenik", "hypoallergenic",
                "kuş tüyü", "kaz tüyü", "feather", "down pillow", "sentetik", "synthetic",
                "toz", "akar", "mite", "dust", "astım", "asthma",
                "lateks", "latex", "yün", "wool",
                "kedi tüyü", "köpek tüyü", "evcil hayvan", "pet hair", "dander",
                "parfüm", "koku", "deterjan", "çamaşır suyu", "kimyasal", "fragrance", "chemical",
                "küf", "nem", "mold", "temiz", "anti-alerjik"
            ]

            food_allergen_keywords = [
                "gluten", "çölyak", "celiac", "buğday", "wheat",
                "laktoz", "lactose", "süt", "dairy", "kazein",
                "fıstık", "yer fıstığı", "fındık", "ceviz", "badem", "kaju", "kuruyemiş", "nut", "peanut", "almond",
                "deniz ürünü", "kabuklu", "karides", "istakoz", "midye", "balık", "shellfish", "seafood", "fish",
                "yumurta", "egg",
                "soya", "soy",
                "susam", "sesame",
                "kereviz", "celery", "hardal", "mustard", "acı bakla", "lupin", "sülfit", "sulphite"
            ]

            location_preference_keywords = ["yüksek", "manzara", "deniz", "sessiz", "balkon", "köşe", "view", "quiet"]

            has_room_allergy = (not has_negation) and any(keyword in normalized_preference for keyword in room_allergen_keywords)
            has_food_allergy = (not has_negation) and any(keyword in normalized_preference for keyword in food_allergen_keywords)
            has_location_request = any(keyword in normalized_preference for keyword in location_preference_keywords)

            if has_food_allergy:
                food_allergy_task = {
                    "properties": {
                        "hs_task_subject": "[F&B / Mutfak] KRİTİK GIDA ALERJENİ UYARISI",
                        "hs_task_body": f"HAYATİ ÖNEM! Misafirin gıda alerjisi/hassasiyeti tespit edildi: '{payload.oda_tercihi}'. Restoran, açık büfe ve oda servisi kayıtlarına acil alerjen uyarısı işlenmeli, mutfak şefine bilgi verilmelidir.",
                        "hs_task_status": "WAITING",
                        "hs_task_priority": "HIGH",
                        "hs_timestamp": current_timestamp
                    },
                    "associations": [{"to": {"id": contact_id}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 204}]}]
                }
                requests.post(tasks_endpoint_url, json=food_allergy_task, headers=request_headers)
                triggered_tasks.append("[F&B / Mutfak] KRİTİK GIDA ALERJENİ UYARISI")
                print(" -> KURAL 2.A1 TETİKLENDİ: F&B / Mutfak departmanına gıda alerjeni görevi atandı.")

            if has_room_allergy:
                room_allergy_task = {
                    "properties": {
                        "hs_task_subject": "[Housekeeping] SAĞLIK/ALERJİ: Özel Oda Hazırlığı",
                        "hs_task_body": f"DİKKAT! Misafirin oda/sağlık hassasiyeti var: '{payload.oda_tercihi}'. Kuş tüyü tekstiller sentetik/hipoalerjenik olanlarla değiştirilmeli, parfümsüz ürünlerle anti-alerjik temizlik yapılmalıdır.",
                        "hs_task_status": "WAITING",
                        "hs_task_priority": "HIGH",
                        "hs_timestamp": current_timestamp
                    },
                    "associations": [{"to": {"id": contact_id}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 204}]}]
                }
                requests.post(tasks_endpoint_url, json=room_allergy_task, headers=request_headers)
                triggered_tasks.append("[Housekeeping] SAĞLIK/ALERJİ: Özel Oda Hazırlığı")
                print(" -> KURAL 2.A2 TETİKLENDİ: Housekeeping departmanına alerji görevi atandı.")

            if has_location_request:
                room_allocation_task = {
                    "properties": {
                        "hs_task_subject": "[Ön Büro (Resepsiyon)] ODA TAHSİSİ: Manzara / Konum Talebi",
                        "hs_task_body": f"Misafirin oda konumu talebi var: '{payload.oda_tercihi}'. Check-in öncesi oda blokajı buna göre yapılmalı.",
                        "hs_task_status": "WAITING",
                        "hs_task_priority": "MEDIUM",
                        "hs_timestamp": current_timestamp
                    },
                    "associations": [{"to": {"id": contact_id}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 204}]}]
                }
                requests.post(tasks_endpoint_url, json=room_allocation_task, headers=request_headers)
                triggered_tasks.append("[Ön Büro (Resepsiyon)] ODA TAHSİSİ: Manzara / Konum Talebi")
                print(" -> KURAL 2.B TETİKLENDİ: Ön Büro departmanına görev atandı.")

            if not (has_food_allergy or has_room_allergy or has_location_request):
                standard_preference_task = {
                    "properties": {
                        "hs_task_subject": "[Misafir İlişkileri] Özel Oda Tercihi Notu",
                        "hs_task_body": f"Misafirin notu: '{payload.oda_tercihi}'. İlgili departmanlara bilgi veriniz.",
                        "hs_task_status": "WAITING",
                        "hs_task_priority": "LOW",
                        "hs_timestamp": current_timestamp
                    },
                    "associations": [{"to": {"id": contact_id}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 204}]}]
                }
                requests.post(tasks_endpoint_url, json=standard_preference_task, headers=request_headers)
                triggered_tasks.append("[Misafir İlişkileri] Özel Oda Tercihi Notu")
                print(" -> KURAL 2.C TETİKLENDİ: Misafir İlişkileri departmanına standart görev atandı.")

        return {
            "durum": "başarılı",
            "islem": operation_status,
            "hubspot_kisi_id": contact_id,
            "misafir": f"{payload.isim} {payload.soyisim}",
            "tetiklenen_gorevler": triggered_tasks
        }
    else:
        print("HATA:", upsert_response.text)
        raise HTTPException(status_code=502, detail=f"HubSpot API hatası: {upsert_response.text}")


@app.get("/misafirler")
def list_hotel_guests(
    isim: Optional[str] = None,
    eposta: Optional[str] = None
):
    print("\n--- OTEL MİSAFİRLERİ SORGULANIYOR ---")
    request_headers = build_hubspot_headers()
    contacts_search_url = "https://api.hubapi.com/crm/v3/objects/contacts/search"

    extra_filters = []
    if isim and isim.strip():
        extra_filters.append({"propertyName": "firstname", "operator": "CONTAINS_TOKEN", "value": f"*{isim.strip()}*"})
    if eposta and eposta.strip():
        extra_filters.append({"propertyName": "email", "operator": "CONTAINS_TOKEN", "value": f"*{eposta.strip()}*"})

    search_filter_groups = [
        {"filters": [{"propertyName": "oda_tercihi", "operator": "HAS_PROPERTY"}] + extra_filters},
        {"filters": [{"propertyName": "ozel_gun", "operator": "HAS_PROPERTY"}] + extra_filters}
    ]

    guest_records = []
    pagination_cursor = None

    while True:
        search_payload = {
            "filterGroups": search_filter_groups,
            "properties": ["firstname", "lastname", "email", "oda_tercihi", "ozel_gun"],
            "limit": 100
        }
        if pagination_cursor:
            search_payload["after"] = pagination_cursor

        search_response = requests.post(contacts_search_url, json=search_payload, headers=request_headers)

        if search_response.status_code != 200:
            print("HATA:", search_response.text)
            raise HTTPException(status_code=502, detail=f"HubSpot API hatası: {search_response.text}")

        response_data = search_response.json()
        for contact in response_data.get("results", []):
            contact_props = contact.get("properties", {})
            guest_records.append({
                "hubspot_id": contact.get("id"),
                "isim": contact_props.get("firstname"),
                "soyisim": contact_props.get("lastname"),
                "eposta": contact_props.get("email"),
                "oda_tercihi": contact_props.get("oda_tercihi"),
                "ozel_gun": contact_props.get("ozel_gun")
            })

        next_page_token = response_data.get("paging", {}).get("next", {}).get("after")
        if next_page_token:
            pagination_cursor = next_page_token
        else:
            break

    return {
        "durum": "başarılı",
        "toplam_otel_misafiri": len(guest_records),
        "misafirler": guest_records
    }


@app.put("/misafirler")
def update_hotel_guest(
    payload: GuestUpdatePayload,
    hubspot_id: Optional[str] = None,
    eposta: Optional[str] = None,
    isim: Optional[str] = None,
    soyisim: Optional[str] = None
):
    print("\n--- MİSAFİR GÜNCELLEME İSTEĞİ İŞLENİYOR ---")
    request_headers = build_hubspot_headers()

    if not any([hubspot_id, eposta, isim]):
        raise HTTPException(
            status_code=400,
            detail="Güncellenecek misafiri bulmak için hubspot_id, eposta veya isim parametrelerinden en az biri girilmelidir."
        )

    updated_properties = {}
    if payload.isim is not None:
        updated_properties["firstname"] = payload.isim
    if payload.soyisim is not None:
        updated_properties["lastname"] = payload.soyisim
    if payload.eposta is not None:
        updated_properties["email"] = payload.eposta
    if payload.oda_tercihi is not None:
        updated_properties["oda_tercihi"] = payload.oda_tercihi
    if payload.ozel_gun is not None:
        updated_properties["ozel_gun"] = payload.ozel_gun

    if not updated_properties:
        raise HTTPException(status_code=400, detail="Güncellenecek en az bir yeni değer gönderilmelidir.")

    target_contact_id = hubspot_id.strip() if hubspot_id and hubspot_id.strip() else None

    if not target_contact_id:
        contacts_search_url = "https://api.hubapi.com/crm/v3/objects/contacts/search"
        search_filters = []

        if eposta and eposta.strip():
            search_filters.append({"propertyName": "email", "operator": "EQ", "value": eposta.strip()})
        if isim and isim.strip():
            search_filters.append({"propertyName": "firstname", "operator": "EQ", "value": isim.strip()})
        if soyisim and soyisim.strip():
            search_filters.append({"propertyName": "lastname", "operator": "EQ", "value": soyisim.strip()})

        search_payload = {
            "filterGroups": [{"filters": search_filters}],
            "properties": ["firstname", "lastname", "email"]
        }

        search_response = requests.post(contacts_search_url, json=search_payload, headers=request_headers)
        if search_response.status_code != 200:
            raise HTTPException(status_code=502, detail=f"HubSpot arama hatası: {search_response.text}")

        matched_results = search_response.json().get("results", [])

        if len(matched_results) == 0:
            raise HTTPException(status_code=404, detail="Belirtilen bilgilere sahip misafir bulunamadı.")
        elif len(matched_results) > 1:
            duplicate_candidates = [
                {
                    "hubspot_id": item.get("id"),
                    "isim": item.get("properties", {}).get("firstname"),
                    "soyisim": item.get("properties", {}).get("lastname"),
                    "eposta": item.get("properties", {}).get("email")
                }
                for item in matched_results
            ]
            raise HTTPException(
                status_code=409,
                detail={
                    "mesaj": "Aynı kriterle birden fazla misafir bulundu. Lütfen eposta, soyisim veya hubspot_id ile daraltın.",
                    "eslesen_misafirler": duplicate_candidates
                }
            )

        target_contact_id = matched_results[0]["id"]

    contact_update_url = f"https://api.hubapi.com/crm/v3/objects/contacts/{target_contact_id}"
    update_response = requests.patch(contact_update_url, json={"properties": updated_properties}, headers=request_headers)

    if update_response.status_code == 200:
        updated_props = update_response.json().get("properties", {})
        return {
            "durum": "başarılı",
            "mesaj": "Misafir bilgileri güncellendi.",
            "misafir": {
                "hubspot_id": target_contact_id,
                "isim": updated_props.get("firstname"),
                "soyisim": updated_props.get("lastname"),
                "eposta": updated_props.get("email"),
                "oda_tercihi": updated_props.get("oda_tercihi"),
                "ozel_gun": updated_props.get("ozel_gun")
            }
        }
    elif update_response.status_code == 404:
        raise HTTPException(status_code=404, detail="Belirtilen HubSpot ID'ye ait misafir bulunamadı.")
    else:
        print("HATA:", update_response.text)
        raise HTTPException(status_code=502, detail=f"HubSpot API hatası: {update_response.text}")