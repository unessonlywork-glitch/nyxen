#!/usr/bin/env python3
"""
NYXEN service: WhatsApp + Instagram messages from the terminal (your OWN accounts).
Uses unofficial libraries: neonize (WhatsApp) and instagrapi (Instagram).
Session files and saved messages are readable by you only (folder 700, files 600).
"""
import getpass
import json
import os
import re
import shutil
import threading
import time

from .common import APP_DIR, G, R, Y, C, B, X, user_home
from .common import ensure_pip as ensure

DATA = os.path.join(APP_DIR, "messenger")
OLD_DATA = os.path.join(user_home(), ".nyxen", "messenger")  # folder of the old version
WA_DB = os.path.join(DATA, "whatsapp.db")
WA_LOG = os.path.join(DATA, "whatsapp_messages.jsonl")
IG_SESSION = os.path.join(DATA, "instagram_session.json")


def ask(prompt):
    return input(f"{B}{prompt}{X}").strip()


def yes(question):
    return ask(f"{question} [y/N] : ").lower() in ("y", "yes")


def clean(text):
    """Remove control characters: a received message must not control your terminal."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", str(text or ""))


def secure_storage():
    """Session files give full access to the account: only the owner may read them."""
    if os.path.isdir(OLD_DATA) and not os.path.exists(DATA):
        os.makedirs(os.path.dirname(DATA), mode=0o700, exist_ok=True)
        shutil.move(OLD_DATA, DATA)  # keep the sessions of the old version
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    os.chmod(DATA, 0o700)
    for name in os.listdir(DATA):
        os.chmod(os.path.join(DATA, name), 0o600)
    user = os.environ.get("SUDO_USER")
    if user and os.geteuid() == 0:
        for p in [os.path.dirname(DATA), DATA] + [os.path.join(DATA, n) for n in os.listdir(DATA)]:
            shutil.chown(p, user=user)


# ====================== WhatsApp ======================

class WhatsApp:
    def __init__(self):
        from neonize.client import NewClient
        from neonize.events import ConnectedEv, MessageEv
        from neonize.utils.jid import build_jid

        self.build_jid = build_jid
        self.ready = threading.Event()
        self.error = None
        self.live = True  # print incoming messages as they arrive
        self.client = NewClient(WA_DB)

        @self.client.event(ConnectedEv)
        def on_connected(_client, _ev):
            self.ready.set()

        @self.client.event(MessageEv)
        def on_message(_client, ev):
            self.save_incoming(ev)

        self.thread = threading.Thread(target=self._connect, daemon=True)

    def _connect(self):
        try:
            self.client.connect()
        except Exception as e:
            self.error = e

    def start(self):
        print(f"{C}[*] Connecting to WhatsApp...{X}")
        print(f"{Y}First time only: a QR code appears. On your phone open WhatsApp > "
              f"Linked devices > Link a device, and scan it.{X}")
        self.thread.start()
        end = time.time() + 120
        while time.time() < end and not self.error and self.thread.is_alive():
            if self.ready.wait(0.5):
                secure_storage()
                print(f"{G}[+] Connected.{X}")
                return True
        print(f"{R}Could not connect: {self.error or 'timed out (QR not scanned?)'}{X}")
        return False

    def stop(self):
        try:
            self.client.stop()
            self.thread.join(5)
        except Exception:
            pass

    def save_incoming(self, ev):
        src = ev.Info.MessageSource
        msg = ev.Message
        text = msg.conversation or msg.extendedTextMessage.text
        if not text:
            kind = next((f.name for f, _ in msg.ListFields() if f.name.endswith("Message")), "")
            if not kind or kind == "protocolMessage":
                return
            text = f"[{kind.replace('Message', '')} - open it on your phone]"
        ts = ev.Info.Timestamp
        item = {
            "chat": f"{src.Chat.User}@{src.Chat.Server}",
            "name": "me" if src.IsFromMe else clean(ev.Info.Pushname or src.Sender.User),
            "group": src.IsGroup,
            "text": clean(text),
            "time": ts / 1000 if ts > 1e11 else ts,
        }
        with open(WA_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(item) + "\n")
        os.chmod(WA_LOG, 0o600)
        if self.live and not src.IsFromMe:
            tag = " (group)" if src.IsGroup else ""
            print(f"\n{G}[new] {item['name']}{tag}:{X} {item['text']}")

    def history(self):
        try:
            with open(WA_LOG, encoding="utf-8") as f:
                return [json.loads(l) for l in f if l.strip()]
        except (OSError, ValueError):
            return []

    def recent_chats(self):
        chats = {}
        for m in self.history():
            title = chats.pop(m["chat"], None)
            if m["name"] != "me" and not m["group"]:
                title = m["name"]
            elif not title:
                title = ("Group " if m["group"] else "") + m["chat"].split("@")[0]
            chats[m["chat"]] = title  # re-inserted: newest ends up last
        return list(chats.items())[::-1][:15]

    def pick_contact(self):
        query = ask("Contact name or phone number (with country code, 0 = back): ")
        if query in ("", "0"):
            return None
        digits = re.sub(r"[ +\-()]", "", query)
        if digits.isdigit():
            digits = digits[2:] if digits.startswith("00") else digits
            if digits.startswith("0"):
                print(f"{R}Use the country code instead of the first 0 (Morocco: 2126...).{X}")
                return None
            found = self.client.is_on_whatsapp("+" + digits)
            if not found or not found[0].IsIn:
                print(f"{R}This number is not on WhatsApp.{X}")
                return None
            return f"{found[0].JID.User}@{found[0].JID.Server}", "+" + digits
        matches = []
        for c in self.client.contact.get_all_contacts():
            name = clean(c.Info.FullName or c.Info.PushName or c.Info.BusinessName)
            if query.lower() in name.lower():
                matches.append((f"{c.JID.User}@{c.JID.Server}", name))
        if not matches:
            print(f"{Y}No contact found. Try the phone number (contacts can take a minute "
                  f"to sync after the first login).{X}")
            return None
        return choose(matches[:15])

    def chat(self, jid, title):
        user, server = jid.split("@")
        target = self.build_jid(user, server)
        print(f"\n{B}Chat with {title}{X}")
        for m in [m for m in self.history() if m["chat"] == jid][-15:]:
            show(m["time"], m["name"], m["text"])
        print(f"{C}Type and press Enter to send. /back = leave the chat.{X}")
        while True:
            text = ask("you > ")
            if text == "/back":
                return
            if not text:
                continue
            try:
                self.client.send_message(target, text)
            except Exception as e:
                print(f"{R}Not sent: {e}{X}")
                continue
            with open(WA_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps({"chat": jid, "name": "me", "group": server == "g.us",
                                    "text": text, "time": time.time()}) + "\n")
            print(f"{G}  sent{X}")


def choose(items):
    """items = [(id, title)]. Return the chosen pair or None."""
    for i, (_, title) in enumerate(items, 1):
        print(f"  {G}[{i}]{X} {title}")
    print(f"  {R}[0]{X} Back")
    c = ask("choose > ")
    return items[int(c) - 1] if c.isdigit() and 1 <= int(c) <= len(items) else None


def show(when, name, text):
    stamp = time.strftime("%d/%m %H:%M", time.localtime(when))
    print(f"{C}{stamp}{X} {B}{name}:{X} {text}")


def whatsapp_menu():
    if not ensure("neonize", "neonize"):
        return
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        print(f"{Y}Missing ffmpeg. Run: sudo apt install ffmpeg libmagic1{X}")
        return
    wa = WhatsApp()
    try:
        if not wa.start():
            return
        while True:
            print(f"\n{B}WhatsApp{X}")
            print(f"  {G}[1]{X} Recent chats\n  {G}[2]{X} New message\n"
                  f"  {G}[3]{X} Wait for messages\n  {G}[4]{X} Erase saved messages\n"
                  f"  {G}[5]{X} Disconnect this PC (delete the session)\n  {R}[0]{X} Back")
            c = ask("whatsapp > ")
            if c == "0":
                return
            if c == "1":
                chats = wa.recent_chats()
                if not chats:
                    print(f"{Y}Nothing yet. Messages received while this is open are saved here.{X}")
                    continue
                picked = choose(chats)
                if picked:
                    wa.chat(*picked)
            elif c == "2":
                picked = wa.pick_contact()
                if picked:
                    wa.chat(*picked)
            elif c == "4":
                if yes("Delete every message saved on this PC ?"):
                    if os.path.exists(WA_LOG):
                        os.remove(WA_LOG)
                    print(f"{G}[+] Erased.{X}")
            elif c == "5":
                if yes("Delete the WhatsApp session of this PC ?"):
                    wa.stop()
                    for path in (WA_DB, WA_LOG):
                        if os.path.exists(path):
                            os.remove(path)
                    print(f"{G}[+] Deleted here. Also remove this PC in WhatsApp > "
                          f"Linked devices on your phone.{X}")
                    return
            elif c == "3":
                print(f"{C}Listening... press Ctrl+C to return.{X}")
                try:
                    while True:
                        time.sleep(1)
                except KeyboardInterrupt:
                    print()
    finally:
        wa.stop()
        secure_storage()


# ====================== Instagram ======================

def ig_login():
    from instagrapi import Client
    from instagrapi.exceptions import LoginRequired, TwoFactorRequired

    cl = Client()
    cl.delay_range = [1, 3]  # act at human speed
    cl.challenge_code_handler = lambda username, choice: ask(
        f"Instagram sent a security code ({choice}). Type it: ")
    old_device = None
    if os.path.isfile(IG_SESSION):
        try:
            cl.load_settings(IG_SESSION)
            cl.account_info()
            print(f"{G}[+] Logged in (saved session).{X}")
            return cl
        except LoginRequired:
            old_device = cl.get_settings().get("uuids")
            print(f"{Y}Session expired, please log in again.{X}")
            cl.set_settings({})
            if old_device:
                cl.set_uuids(old_device)  # same "phone" = fewer security checks
        except Exception as e:  # network down, damaged file...
            print(f"{Y}Saved session could not be used ({e}). Please log in again.{X}")
            cl.set_settings({})

    print(f"{Y}Your password is not saved, only the login session.{X}")
    user = ask("Instagram username (0 = back): ")
    if user in ("", "0"):
        return None
    password = getpass.getpass("Password (hidden while typing): ")
    try:
        cl.login(user, password)
    except TwoFactorRequired:
        cl.login(user, password, verification_code=ask("2FA code: "))
    cl.dump_settings(IG_SESSION)
    os.chmod(IG_SESSION, 0o600)
    secure_storage()
    print(f"{G}[+] Logged in.{X}")
    return cl


def ig_name(cl, thread):
    title = thread.thread_title or ", ".join(u.username for u in thread.users)
    return clean(title) or "Unknown"


def ig_chat(cl, thread_id, title, users):
    names = {str(u.pk): u.username for u in users}
    seen = set()

    def refresh():
        for m in reversed(cl.direct_messages(thread_id, amount=15)):
            if m.id in seen:
                continue
            seen.add(m.id)
            who = "me" if str(m.user_id) == str(cl.user_id) else names.get(str(m.user_id), title)
            text = m.text or f"[{m.item_type} - open it in the app]"
            show(m.timestamp.timestamp(), clean(who), clean(text))

    print(f"\n{B}Chat with {title}{X}")
    refresh()
    print(f"{C}Type to send. Empty Enter = check new messages. /back = leave.{X}")
    while True:
        text = ask("you > ")
        if text == "/back":
            return
        try:
            if text:
                sent = cl.direct_send(text, thread_ids=[int(thread_id)])
                seen.add(sent.id)
                print(f"{G}  sent{X}")
            else:
                refresh()
        except Exception as e:
            print(f"{R}Instagram error: {e}{X}")


def instagram_menu():
    if not ensure("instagrapi", "instagrapi"):
        return
    cl = ig_login()
    if not cl:
        return
    while True:
        print(f"\n{B}Instagram{X}")
        print(f"  {G}[1]{X} Inbox\n  {G}[2]{X} New message (by username)\n"
              f"  {G}[3]{X} Log out\n  {R}[0]{X} Back")
        c = ask("instagram > ")
        try:
            if c == "0":
                return
            if c == "1":
                threads = {t.id: t for t in cl.direct_threads(amount=15)}
                picked = choose([(i, ig_name(cl, t))
                                 for i, t in threads.items()])
                if picked:
                    t = threads[picked[0]]
                    ig_chat(cl, t.id, ig_name(cl, t), t.users)
            elif c == "2":
                username = ask("Username: ").lstrip("@")
                if not username:
                    continue
                uid = cl.user_id_from_username(username)
                text = ask(f"Message to @{username} (empty = cancel): ")
                if text:
                    cl.direct_send(text, user_ids=[int(uid)])
                    print(f"{G}[+] Sent.{X}")
            elif c == "3" and yes("Log out and delete the saved session ?"):
                try:
                    cl.logout()
                finally:
                    os.remove(IG_SESSION)
                return
        except KeyboardInterrupt:
            print()
        except Exception as e:
            print(f"{R}Instagram error: {e}{X}")


# ====================== Entry point ======================

def messenger():
    print(f"{B}Messages{X}\n")
    secure_storage()
    print(f"{Y}Note: these are unofficial connections. WhatsApp / Instagram can restrict an "
          f"account that uses them, so send only normal, personal messages.{X}\n")
    print(f"  {G}[1]{X} WhatsApp\n  {G}[2]{X} Instagram\n  {R}[0]{X} Back\n")
    c = ask("messages > ")
    if c == "1":
        whatsapp_menu()
    elif c == "2":
        instagram_menu()
    else:
        return "back"
