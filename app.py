import streamlit as st
import imaplib
import smtplib
import email
from email.header import decode_header
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import openai
import google.generativeai as genai
import time

# --- KONFIGURACE STRÁNKY ---
st.set_page_config(page_title="Profi Email Manager", layout="wide")

# --- GLOBAL VARIABLES ---
if 'valid_model_name' not in st.session_state: st.session_state['valid_model_name'] = None
if 'emails' not in st.session_state: st.session_state['emails'] = []
if 'drafts' not in st.session_state: st.session_state['drafts'] = {} 
if 'selected_ids' not in st.session_state: st.session_state['selected_ids'] = []
if 'ai_verified' not in st.session_state: st.session_state['ai_verified'] = False

# --- POMOCNÉ FUNKCE ---

def get_decoded_header(header_value):
    """Dekóduje hlavičku emailu."""
    if not header_value: return ""
    decoded_list = decode_header(header_value)
    header_text = ""
    for text, encoding in decoded_list:
        if isinstance(text, bytes):
            try:
                header_text += text.decode(encoding if encoding else "utf-8", errors="ignore")
            except:
                header_text += text.decode("utf-8", errors="ignore")
        else:
            header_text += str(text)
    return header_text

def get_email_body(msg):
    """Získá textový obsah emailu."""
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            content_disposition = str(part.get("Content-Disposition"))
            if content_type == "text/plain" and "attachment" not in content_disposition:
                try:
                    body = part.get_payload(decode=True).decode()
                except:
                    pass
                break 
    else:
        try:
            body = msg.get_payload(decode=True).decode()
        except:
            pass
    return body

def get_email_address(sender_string):
    """Vytáhne čistý email (např. jan@novak.cz) z řetězce 'Jan Novak <jan@novak.cz>'."""
    if "<" in sender_string and ">" in sender_string:
        return sender_string.split("<")[1].strip(">")
    return sender_string.strip()

def fetch_interaction_history(mail, sender_email, limit=3):
    """Najde poslední emaily vyměněné s tímto odesílatelem."""
    history_text = ""
    try:
        status, messages = mail.search(None, f'(FROM "{sender_email}")')
        if status == "OK":
            email_ids = messages[0].split()
            relevant_ids = email_ids[-limit:]
            for e_id in relevant_ids:
                res, msg_data = mail.fetch(e_id, "(RFC822)")
                msg = email.message_from_bytes(msg_data[0][1])
                subj = get_decoded_header(msg["Subject"])
                body = get_email_body(msg)
                history_text += f"--- Historie (Předmět: {subj}) ---\n{body[:500]}...\n\n"
    except Exception as e:
        pass
    return history_text

def verify_ai_connection(provider, api_key):
    """Ověří, zda je API klíč platný a vrátí použitelný model."""
    if not api_key:
        return False, "Chybí API klíč."
    
    try:
        if provider == "OpenAI (GPT-4o)":
            client = openai.OpenAI(api_key=api_key)
            client.models.list() # Testovací volání
            return True, "gpt-4o"
            
        elif provider == "Google Gemini":
            genai.configure(api_key=api_key)
            # Získáme seznam dostupných modelů pro tento klíč
            available_models = [m.name for m in genai.list_models() if 'generateContent' in m.supported_generation_methods]
            
            # Preferujeme Flash, pak Pro, pak cokoliv co začíná na gemini
            preferred_order = ['models/gemini-1.5-flash', 'models/gemini-pro', 'models/gemini-1.5-pro']
            
            selected_model = None
            
            # 1. Zkusíme najít přesnou shodu z preferovaných
            for pref in preferred_order:
                if pref in available_models:
                    selected_model = pref
                    break
            
            # 2. Pokud není, vezmeme první dostupný 'gemini' model
            if not selected_model:
                for m in available_models:
                    if 'gemini' in m:
                        selected_model = m
                        break
            
            if selected_model:
                # Ořízneme 'models/' prefix pro inicializaci, pokud tam je
                clean_name = selected_model.replace("models/", "")
                return True, clean_name
            else:
                return False, "Klíč je platný, ale nenašel jsem žádný model pro generování textu."

    except Exception as e:
        return False, f"Chyba ověření: {str(e)}"

    return False, "Neznámá chyba."

# --- UI LAYOUT ---

st.title("📧 Profi Email Manager")

# 1. SIDEBAR - NASTAVENÍ
with st.sidebar:
    st.header("🔑 Přihlášení k Emailu")
    user_email = st.text_input("Gmail Adresa", placeholder="novak@gmail.com")
    app_password = st.text_input("App Password", type="password", help="Vygenerujte v nastavení Google účtu")
    
    st.divider()
    
    st.header("🧠 Nastavení AI")
    ai_provider = st.selectbox("Vyberte AI model", ["OpenAI (GPT-4o)", "Google Gemini"])
    
    api_key_label = "OpenAI API Key" if ai_provider == "OpenAI (GPT-4o)" else "Google Gemini API Key"
    ai_api_key = st.text_input(api_key_label, type="password")
    
    # Tlačítko pro ověření klíče
    if st.button("🔍 Ověřit funkčnost AI klíče"):
        is_valid, result_msg = verify_ai_connection(ai_provider, ai_api_key)
        if is_valid:
            st.session_state['ai_verified'] = True
            st.session_state['valid_model_name'] = result_msg 
            st.success(f"✅ Připojeno! Použiji model: {result_msg}")
        else:
            st.session_state['ai_verified'] = False
            st.error(f"❌ Chyba: {result_msg}")

    st.divider()
    
    # --- PŘEPÍNAČ REŽIMŮ (Manuální vs Automat) ---
    mode = st.radio("Režim aplikace:", ["Manuální ovládání", "🤖 Auto-Pilot (Plná automatizace)"])

# ---------------------------------------------------------
# REŽIM 1: MANUÁLNÍ OVLÁDÁNÍ (PŮVODNÍ FUNKCIONALITA)
# ---------------------------------------------------------
if mode == "Manuální ovládání":
    
    # Sidebar Filtry (zobrazit jen v manuálním režimu)
    with st.sidebar:
        st.header("⚙️ Filtry emailů")
        filter_type = st.radio("Zobrazit:", ["Všechny", "Jen nepřečtené (Unseen)"])
        email_limit = st.slider("Počet načtených emailů", 5, 50, 10)
        
        if st.button("🔄 Načíst emaily"):
            if user_email and app_password:
                try:
                    st.session_state['emails'] = [] 
                    mail = imaplib.IMAP4_SSL("imap.gmail.com")
                    mail.login(user_email, app_password)
                    mail.select("inbox")
                    
                    search_criteria = "UNSEEN" if filter_type == "Jen nepřečtené (Unseen)" else "ALL"
                    status, messages = mail.search(None, search_criteria)
                    email_ids = messages[0].split()
                    email_ids = email_ids[-email_limit:]
                    
                    loaded_emails = []
                    progress_bar = st.progress(0)
                    
                    for i, e_id in enumerate(reversed(email_ids)):
                        res, msg_data = mail.fetch(e_id, "(RFC822)")
                        for response_part in msg_data:
                            if isinstance(response_part, tuple):
                                msg = email.message_from_bytes(response_part[1])
                                subject = get_decoded_header(msg["Subject"])
                                sender = get_decoded_header(msg["From"])
                                body = get_email_body(msg)
                                
                                loaded_emails.append({
                                    "id": e_id.decode(),
                                    "subject": subject,
                                    "sender": sender,
                                    "sender_email": get_email_address(sender),
                                    "body": body
                                })
                        progress_bar.progress((i + 1) / len(email_ids))
                    
                    st.session_state['emails'] = loaded_emails
                    st.success(f"Načteno {len(loaded_emails)} emailů.")
                    mail.logout()
                except Exception as e:
                    st.error(f"Chyba IMAP: {e}")
            else:
                st.warning("Vyplň přihlašovací údaje k emailu.")

    st.subheader("📨 Seznam emailů")

    with st.form("email_selection_form"):
        selected_emails_indices = []
        if st.session_state['emails']:
            for idx, email_data in enumerate(st.session_state['emails']):
                col_check, col_content = st.columns([1, 15])
                with col_check:
                    is_selected = st.checkbox("", key=f"chk_{email_data['id']}")
                    if is_selected:
                        selected_emails_indices.append(idx)
                with col_content:
                    with st.expander(f"**{email_data['sender']}**: {email_data['subject']}"):
                        st.text(email_data['body'][:500] + "...") 
        else:
            st.info("Žádné emaily. Načtěte je v menu vlevo.")

        submit_selection = st.form_submit_button("🔽 Vybrat označené a přejít k AI")

    if submit_selection and selected_emails_indices:
        st.session_state['selected_indices'] = selected_emails_indices
        st.info(f"Vybráno {len(selected_emails_indices)} emailů.")


    st.divider()

    # SEKCE - ODPOVÍDÁNÍ
    if 'selected_indices' in st.session_state and st.session_state['selected_indices']:
        st.header("🤖 AI Centrum odpovědí")
        
        global_instruction = st.text_area("Instrukce pro AI", placeholder="Buď stručný, poděkuj...")

        col_gen, col_send = st.columns(2)
        
        with col_gen:
            if st.button("✨ 1. Vygenerovat návrhy"):
                # KONTROLA, ZDA UŽIVATEL OVĚŘIL KLÍČ
                if not st.session_state.get('ai_verified'):
                    st.error("⚠️ Nejdříve prosím ověřte API klíč v levém menu (tlačítko 'Ověřit funkčnost AI klíče').")
                else:
                    st.session_state['drafts'] = {}
                    
                    current_model_name = st.session_state.get('valid_model_name')
                    gemini_model = None
                    if ai_provider == "Google Gemini":
                        genai.configure(api_key=ai_api_key)
                        gemini_model = genai.GenerativeModel(current_model_name)

                    try:
                        mail_history = imaplib.IMAP4_SSL("imap.gmail.com")
                        mail_history.login(user_email, app_password)
                        mail_history.select("inbox")
                        
                        my_bar = st.progress(0, text="Generuji odpovědi...")
                        
                        indices = st.session_state['selected_indices']
                        for i, idx in enumerate(indices):
                            email_data = st.session_state['emails'][idx]
                            history = fetch_interaction_history(mail_history, email_data['sender_email'])
                            
                            prompt = f"""
                            Jsi asistent. Napiš odpověď na email.
                            HISTORIE: {history}
                            EMAIL OD: {email_data['sender']}
                            PŘEDMĚT: {email_data['subject']}
                            TEXT: {email_data['body']}
                            INSTRUKCE: {global_instruction}
                            """
                            
                            try:
                                draft = ""
                                if ai_provider == "OpenAI (GPT-4o)":
                                    
                                    # Inicializace klienta pro OpenAI
                                    client = openai.OpenAI(api_key=ai_api_key)
                                    response = client.chat.completions.create(
                                        model="gpt-4o",
                                        messages=[{"role": "user", "content": prompt}]
                                    )
                                    draft = response.choices[0].message.content
                                
                                elif ai_provider == "Google Gemini":
                                    response = gemini_model.generate_content(prompt)
                                    draft = response.text
                                
                                st.session_state['drafts'][email_data['id']] = draft
                            except Exception as e:
                                st.session_state['drafts'][email_data['id']] = f"Chyba: {e}"
                            
                            my_bar.progress((i + 1) / len(indices))
                        
                        mail_history.logout()
                        st.success("Hotovo!")
                        
                    except Exception as e:
                        st.error(f"Chyba připojení k emailu pro historii: {e}")

        # ZOBRAZENÍ DRAFTŮ
        if st.session_state.get('drafts'):
            st.subheader("📝 Kontrola")
            for idx in st.session_state['selected_indices']:
                eid = st.session_state['emails'][idx]['id']
                if eid in st.session_state['drafts']:
                    val = st.session_state['drafts'][eid]
                    st.session_state['drafts'][eid] = st.text_area(f"Odpověď ID {eid}", value=val, height=150)

            st.markdown("---")
            with col_send:
                if st.button("🚀 2. Odeslat emaily"):
                    try:
                        server = smtplib.SMTP_SSL("smtp.gmail.com", 465)
                        server.login(user_email, app_password)
                        count = 0
                        for idx in st.session_state['selected_indices']:
                            data = st.session_state['emails'][idx]
                            resp = st.session_state['drafts'].get(data['id'])
                            if resp and "Chyba" not in resp:
                                msg = MIMEMultipart()
                                msg['From'] = user_email
                                msg['To'] = data['sender_email']
                                msg['Subject'] = "Re: " + data['subject']
                                msg.attach(MIMEText(resp, 'plain'))
                                server.sendmail(user_email, data['sender_email'], msg.as_string())
                                count += 1
                        server.quit()
                        st.success(f"Odesláno {count} zpráv!")
                        st.session_state['drafts'] = {}
                        st.session_state['selected_indices'] = []
                    except Exception as e:
                        st.error(f"Chyba odesílání: {e}")

# ---------------------------------------------------------
# REŽIM 2: AUTO-PILOT (PLNÁ AUTOMATIZACE)
# ---------------------------------------------------------
elif mode == "🤖 Auto-Pilot (Plná automatizace)":
    
    st.warning("⚠️ POZOR: Tento režim automaticky odpoví na VŠECHNY nepřečtené zprávy. Mějte otevřenou tuto stránku.")
    
    with st.sidebar:
        st.header("⚙️ Konfigurace Auta")
        auto_instruction = st.text_area("Instrukce pro automat", value="Poděkuj za email a napiš, že se ozvu později.", height=150)
        check_interval = st.number_input("Interval kontroly (sekundy)", min_value=10, value=60)
        start_auto = st.button("🚀 SPUSTIT AUTO-PILOTA")

    if start_auto:
        # Validace
        if not user_email or not app_password:
            st.error("Chybí přihlašovací údaje v postranním panelu!")
            st.stop()
        if not st.session_state.get('ai_verified'):
            st.error("Nejdříve ověřte AI klíč v postranním panelu!")
            st.stop()

        # Inicializace AI
        current_model_name = st.session_state.get('valid_model_name')
        gemini_model = None
        openai_client = None
        
        try:
            if ai_provider == "Google Gemini":
                genai.configure(api_key=ai_api_key)
                gemini_model = genai.GenerativeModel(current_model_name)
            elif ai_provider == "OpenAI (GPT-4o)":
                openai_client = openai.OpenAI(api_key=ai_api_key)
        except Exception as e:
            st.error(f"Chyba inicializace AI: {e}")
            st.stop()

        st.success("✅ Auto-Pilot je aktivní. Sleduji schránku...")
        
        # Kontejner pro logy
        log_container = st.empty()
        logs = []
        
        # NEKONEČNÁ SMYČKA
        while True:
            try:
                # 1. Připojení k IMAP
                mail = imaplib.IMAP4_SSL("imap.gmail.com")
                mail.login(user_email, app_password)
                mail.select("inbox")
                
                # Hledáme POUZE nepřečtené (UNSEEN)
                status, messages = mail.search(None, 'UNSEEN')
                
                if status == "OK":
                    email_ids = messages[0].split()
                    
                    if not email_ids:
                        logs.append(f"💤 {time.strftime('%H:%M:%S')}: Žádné nové zprávy.")
                    else:
                        for e_id in email_ids:
                            try:
                                # Načtení emailu
                                res, msg_data = mail.fetch(e_id, "(RFC822)")
                                msg = email.message_from_bytes(msg_data[0][1])
                                subject = get_decoded_header(msg["Subject"])
                                sender = get_decoded_header(msg["From"])
                                sender_addr = get_email_address(sender)
                                body = get_email_body(msg)
                                
                                logs.append(f"📩 {time.strftime('%H:%M:%S')}: Nový email od {sender_addr}: {subject}")
                                
                                # Generování odpovědi
                                prompt = f"""
                                Jsi automatický asistent. Odpověz na tento email.
                                Pokud je to spam nebo reklama, odpověz pouze slovem "SPAM".
                                EMAIL OD: {sender}
                                PŘEDMĚT: {subject}
                                TEXT: {body}
                                INSTRUKCE: {auto_instruction}
                                """
                                
                                draft_reply = ""
                                if ai_provider == "OpenAI (GPT-4o)":
                                    response = openai_client.chat.completions.create(
                                        model="gpt-4o",
                                        messages=[{"role": "user", "content": prompt}]
                                    )
                                    draft_reply = response.choices[0].message.content
                                elif ai_provider == "Google Gemini":
                                    response = gemini_model.generate_content(prompt)
                                    draft_reply = response.text
                                
                                if "SPAM" in draft_reply and len(draft_reply) < 10:
                                    logs.append(f"🗑️ Detekován SPAM, neodpovídám.")
                                else:
                                    # Odeslání odpovědi (SMTP)
                                    server = smtplib.SMTP_SSL("smtp.gmail.com", 465)
                                    server.login(user_email, app_password)
                                    
                                    msg_out = MIMEMultipart()
                                    msg_out['From'] = user_email
                                    msg_out['To'] = sender_addr
                                    msg_out['Subject'] = "Re: " + subject
                                    msg_out.attach(MIMEText(draft_reply, 'plain'))
                                    
                                    server.sendmail(user_email, sender_addr, msg_out.as_string())
                                    server.quit()
                                    
                                    logs.append(f"✅ {time.strftime('%H:%M:%S')}: Odpověď odeslána na {sender_addr}")
                                
                                # Označit email jako přečtený, aby se neodesílal znovu
                                mail.store(e_id, '+FLAGS', '\\Seen')
                                
                            except Exception as e_inner:
                                logs.append(f"❌ Chyba při zpracování emailu ID {e_id}: {e_inner}")

                mail.logout()
                
            except Exception as e:
                logs.append(f"⚠️ Chyba spojení IMAP: {e}")

            # Oříznutí logů a zobrazení
            if len(logs) > 15: logs = logs[-15:]
            
            with log_container.container():
                st.code("\n".join(logs), language="text")
            
            # Pauza před další kontrolou
            time.sleep(check_interval)