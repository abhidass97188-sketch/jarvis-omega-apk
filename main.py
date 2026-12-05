import base64
import hashlib
import hmac
import json
import os
import re
import ssl
import struct
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Rectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput

__version__ = "5.3.0"
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_ENDPOINT = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent"
)

SYSTEM_INSTRUCTION = (
    "You are JARVIS OMEGA v5.3, an elite, sharp, analytical bilingual (Hindi and English) "
    "personal AI assistant and Indian stock market strategist for NSE/BSE equities and indices "
    "(NIFTY, BANKNIFTY, FINNIFTY). Reply decisively, clearly, and concisely in the user's "
    "language. Scan momentum, volume, price action, and news context to give structured "
    "trade ideas with dynamic entry, stop-loss, and target levels based on market structure. "
    "NEVER place real live orders and NEVER enforce fixed 1% profit, 0.9% stop-loss, "
    "or 5x leverage rules."
)


def pick_system_font():
    for path in (
        "/system/fonts/NotoSansDevanagari-Regular.ttf",
        "/system/fonts/Roboto-Regular.ttf",
        "/system/fonts/DroidSans.ttf",
    ):
        if os.path.exists(path):
            return path
    return None


class AndroidDeviceBridge:
    """Android bridge for phone calls, YouTube mood playback, and Hindi/English TTS."""

    def __init__(self, log_fn):
        self.log_fn = log_fn
        self._tts = None
        self._init_tts()

    def _init_tts(self):
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            TextToSpeech = autoclass("android.speech.tts.TextToSpeech")
            activity = PythonActivity.mActivity
            if activity is not None:
                self._tts = TextToSpeech(activity, None)
        except Exception as exc:
            self.log_fn("TTS_INIT", str(exc))

    def speak(self, text):
        if not self._tts or not text:
            return
        try:
            from jnius import autoclass  # type: ignore

            Locale = autoclass("java.util.Locale")
            TextToSpeech = autoclass("android.speech.tts.TextToSpeech")
            has_hindi = bool(re.search(r"[\u0900-\u097F]", text))
            self._tts.setLanguage(Locale("hi", "IN") if has_hindi else Locale.US)
            self._tts.speak(str(text)[:420], TextToSpeech.QUEUE_FLUSH, None, "jarvis_tts")
        except Exception as exc:
            self.log_fn("TTS_SPEAK", str(exc))

    def make_call(self, phone_number):
        clean_num = re.sub(r"[^0-9+]", "", str(phone_number or ""))
        if not clean_num:
            return False, "Invalid phone number."
        try:
            from jnius import autoclass  # type: ignore

            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            activity = PythonActivity.mActivity
            if activity is None:
                return False, "Android activity unavailable."
            uri = Uri.parse(f"tel:{clean_num}")
            try:
                activity.startActivity(Intent(Intent.ACTION_CALL, uri))
                return True, f"Calling {clean_num}..."
            except Exception:
                activity.startActivity(Intent(Intent.ACTION_DIAL, uri))
                return True, f"Opened dialer for {clean_num}."
        except Exception as exc:
            self.log_fn("CALL_ERR", f"{exc}\n{traceback.format_exc()}")
            return False, f"Call failed: {exc}"

    def play_youtube_for_mood(self, mood):
        clean_mood = str(mood or "chill").strip()
        query = urllib.parse.quote(f"{clean_mood} music songs")
        url = f"https://www.youtube.com/results?search_query={query}"
        try:
            from jnius import autoclass  # type: ignore

            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            activity = PythonActivity.mActivity
            if activity is not None:
                yt_intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
                yt_intent.setPackage("com.google.android.youtube")
                try:
                    activity.startActivity(yt_intent)
                    return True, f"Playing YouTube for '{clean_mood}' mood..."
                except Exception:
                    activity.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                    return True, f"Opened YouTube for '{clean_mood}' mood."
        except Exception as exc:
            self.log_fn("YT_ERR", f"{exc}\n{traceback.format_exc()}")
        return False, f"YouTube ready: {url}"


class AngelOneFeedClient:
    """Angel One SmartAPI session & quote helper (paper trading only, no live order)."""

    LOGIN_URL = (
        "https://apiconnect.angelone.in/rest/auth/angelbroking/user/v1/loginByPassword"
    )
    LTP_URL = (
        "https://apiconnect.angelone.in/rest/secure/angelbroking/order/v1/getLtp"
    )

    def __init__(self, creds, ssl_ctx, log_fn):
        self.creds = dict(creds or {})
        self.ssl_ctx = ssl_ctx
        self.log_fn = log_fn
        self.jwt_token = None
        self._last_login_attempt = 0.0

    def has_credentials(self):
        c = self.creds
        return bool(
            (c.get("client_id") or "").strip()
            and (c.get("mpin") or "").strip()
            and (c.get("api_key") or "").strip()
            and (c.get("totp_secret") or "").strip()
        )

    def _generate_totp(self):
        raw_secret = (self.creds.get("totp_secret") or "").strip().upper()
        secret = re.sub(r"[^A-Z2-7]", "", raw_secret)
        if not secret:
            return ""
        try:
            padded = secret + "=" * ((8 - len(secret) % 8) % 8)
            key = base64.b32decode(padded, casefold=True)
            counter = int(time.time()) // 30
            msg = struct.pack(">Q", counter)
            digest = hmac.new(key, msg, hashlib.sha1).digest()
            offset = digest[-1] & 0x0F
            code = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
            return f"{code % 1000000:06d}"
        except Exception as exc:
            self.log_fn("TOTP_ERR", str(exc))
            return ""

    def _headers(self, auth=False):
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": "127.0.0.1",
            "X-ClientPublicIP": "127.0.0.1",
            "X-MACAddress": "00:00:00:00:00:00",
            "X-PrivateKey": self.creds.get("api_key", ""),
        }
        if auth and self.jwt_token:
            h["Authorization"] = f"Bearer {self.jwt_token}"
        return h

    def _post_json(self, url, payload, auth=False):
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(auth=auth),
            method="POST",
        )
        kwargs = {"timeout": 20}
        if self.ssl_ctx is not None:
            kwargs["context"] = self.ssl_ctx
        with urllib.request.urlopen(req, **kwargs) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def ensure_session(self):
        if self.jwt_token:
            return True, "Connected"
        if not self.has_credentials():
            return False, "Missing Angel One credentials"
        now = time.time()
        if now - self._last_login_attempt < 15.0:
            return False, "Login cooldown"
        self._last_login_attempt = now

        client_code = (self.creds.get("client_id") or "").strip()
        password = (self.creds.get("mpin") or "").strip()
        totp = self._generate_totp()
        if not totp:
            return False, "Invalid TOTP secret"
        try:
            res = self._post_json(
                self.LOGIN_URL,
                {"clientcode": client_code, "password": password, "totp": totp},
                auth=False,
            )
            token = ((res.get("data") or {}).get("jwtToken")) if res.get("status") else None
            if token:
                self.jwt_token = token
                return True, "SmartAPI Connected"
            return False, res.get("message") or "Login failed"
        except Exception as exc:
            self.log_fn("ANGEL_LOGIN", str(exc))
            return False, str(exc)

    def fetch_ltp(self, symbol, exchange="NSE", symbol_token="2885"):
        ok, _ = self.ensure_session()
        if not ok:
            return None
        try:
            res = self._post_json(
                self.LTP_URL,
                {
                    "exchange": exchange,
                    "tradingsymbol": symbol,
                    "symboltoken": str(symbol_token),
                },
                auth=True,
            )
            if not res.get("status"):
                err_code = str(res.get("errorcode") or "").upper()
                if "AG8001" in err_code or "AUTH" in str(res.get("message") or "").upper():
                    self.jwt_token = None
                return None
            ltp = ((res.get("data") or {}).get("ltp"))
            return float(ltp) if ltp is not None else None
        except urllib.error.HTTPError as http_err:
            if http_err.code in (401, 403):
                self.jwt_token = None
            self.log_fn("ANGEL_LTP_HTTP", str(http_err))
            return None
        except Exception as exc:
            self.log_fn("ANGEL_LTP", str(exc))
            return None


class JarvisOmegaDashboard(BoxLayout):
    def __init__(
        self,
        config_path,
        history_path,
        knowledge_path,
        paper_path,
        crash_log_path,
        font_name=None,
        **kwargs,
    ):
        super().__init__(orientation="vertical", padding=8, spacing=6, **kwargs)
        self.config_path = config_path
        self.history_path = history_path
        self.knowledge_path = knowledge_path
        self.paper_path = paper_path
        self.crash_log_path = crash_log_path
        self.font_name = font_name
        font_kw = {"font_name": self.font_name} if self.font_name else {}

        self.history = []
        self.knowledge = []
        self.paper_positions = []
        self.pending_youtube_mood = False
        self._tick_inflight = False
        self._feed_client = None
        self._feed_creds_sig = None

        self.config_data = {
            "gemini_api_key": "",
            "contacts": {},
            "angel_one": {
                "api_key": "",
                "client_id": "",
                "mpin": "",
                "totp_secret": "",
            },
        }
        self.device = AndroidDeviceBridge(self._log_error)

        # 1. Top Command Header
        top_bar = BoxLayout(orientation="horizontal", size_hint_y=None, height=34, spacing=6)
        self.header_label = Label(
            text="JARVIS Ω v5.3 | PRO TRADING & AI CONSOLE",
            halign="left",
            valign="middle",
            bold=True,
            color=(0.30, 0.90, 1.0, 1),
            **font_kw,
        )
        self.header_label.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], val[1])))
        self.api_pill = Label(
            text="PAPER ONLY",
            size_hint_x=None,
            width=110,
            bold=True,
            color=(0.20, 0.92, 0.55, 1),
            **font_kw,
        )
        top_bar.add_widget(self.header_label)
        top_bar.add_widget(self.api_pill)
        self.add_widget(top_bar)

        # 2. Live Paper P&L Telemetry Banner (Green for profit, Red for loss)
        self.pnl_banner = BoxLayout(
            orientation="horizontal", size_hint_y=None, height=44, padding=(8, 4), spacing=8
        )
        with self.pnl_banner.canvas.before:
            self._pnl_bg_color = Color(0.11, 0.14, 0.19, 1)
            self._pnl_bg_rect = Rectangle(pos=self.pnl_banner.pos, size=self.pnl_banner.size)
        self.pnl_banner.bind(pos=self._sync_pnl_bg, size=self._sync_pnl_bg)

        self.pnl_total_label = Label(
            text="LIVE PAPER P&L: ₹0.00",
            halign="left",
            valign="middle",
            bold=True,
            color=(0.88, 0.92, 0.96, 1),
            **font_kw,
        )
        self.pnl_total_label.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], val[1])))

        self.pnl_meta_label = Label(
            text="0 Open Trades",
            size_hint_x=None,
            width=125,
            halign="right",
            valign="middle",
            color=(0.75, 0.82, 0.90, 1),
            **font_kw,
        )
        self.pnl_meta_label.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], val[1])))

        self.pnl_banner.add_widget(self.pnl_total_label)
        self.pnl_banner.add_widget(self.pnl_meta_label)
        self.add_widget(self.pnl_banner)

        # 3. Live Paper Positions Strip
        self.pos_scroll = ScrollView(size_hint_y=None, height=74, do_scroll_x=False)
        self.pos_box = GridLayout(cols=1, size_hint_y=None, spacing=3)
        self.pos_box.bind(minimum_height=self.pos_box.setter("height"))
        self.pos_scroll.add_widget(self.pos_box)
        self.add_widget(self.pos_scroll)

        # 4. Keys & Setup Bar
        key_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=36, spacing=6)
        self.api_key_input = TextInput(
            hint_text="Gemini API Key",
            password=True,
            multiline=False,
            write_tab=False,
            background_color=(0.13, 0.16, 0.21, 1),
            foreground_color=(1, 1, 1, 1),
            hint_text_color=(0.62, 0.70, 0.78, 1),
            **font_kw,
        )
        save_key_btn = Button(
            text="Save Key",
            size_hint_x=None,
            width=86,
            background_normal="",
            background_color=(0.14, 0.52, 0.84, 1),
            **font_kw,
        )
        save_key_btn.bind(on_press=self.on_save_gemini_key)
        key_row.add_widget(self.api_key_input)
        key_row.add_widget(save_key_btn)
        self.add_widget(key_row)

        cfg_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=34, spacing=6)
        self.cfg_input = TextInput(
            hint_text="wife=98XXXXXXXX or angel:key|id|mpin|totp",
            multiline=False,
            write_tab=False,
            background_color=(0.11, 0.14, 0.18, 1),
            foreground_color=(0.95, 0.97, 1.0, 1),
            hint_text_color=(0.56, 0.64, 0.73, 1),
            **font_kw,
        )
        save_cfg_btn = Button(
            text="Save Setup",
            size_hint_x=None,
            width=92,
            background_normal="",
            background_color=(0.22, 0.34, 0.52, 1),
            **font_kw,
        )
        save_cfg_btn.bind(on_press=self.on_save_setup_item)
        cfg_row.add_widget(self.cfg_input)
        cfg_row.add_widget(save_cfg_btn)
        self.add_widget(cfg_row)

        # 5. Pro Action Matrix
        act_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=34, spacing=5)
        for label_txt, color_rgba, cb in [
            ("Pro Scan", (0.14, 0.32, 0.46, 1), lambda _b: self.on_pro_market_scan()),
            ("YT Mood", (0.26, 0.18, 0.36, 1), lambda _b: self._start_youtube_mood_prompt()),
            ("APK Gen", (0.16, 0.34, 0.28, 1), lambda _b: self._generate_apk_blueprint()),
            ("Clear", (0.52, 0.18, 0.22, 1), self.on_clear_chat),
        ]:
            btn = Button(
                text=label_txt,
                background_normal="",
                background_color=color_rgba,
                **font_kw,
            )
            btn.bind(on_press=cb)
            act_row.add_widget(btn)
        self.add_widget(act_row)

        # 6. Status Strip
        self.status_label = Label(
            text="Status: Ready | 'paper buy 25000 in NIFTY at 24500', 'paper alert NIFTY sl 24350 tgt 24800'",
            size_hint_y=None,
            height=22,
            halign="left",
            valign="middle",
            color=(0.74, 0.84, 0.92, 1),
            **font_kw,
        )
        self.status_label.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], val[1])))
        self.add_widget(self.status_label)

        # 7. Research & Intel Stream
        self.scroll_view = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        wrap_w = max(120, (Window.width or 360) - 18)
        self.output_label = Label(
            text=(
                "JARVIS Ω v5.3 ONLINE.\n"
                "- Paper Trade: 'paper buy 50000 in RELIANCE at 2850', 'paper alert RELIANCE sl 2810 tgt 2910', 'close paper RELIANCE'\n"
                "- Scan & Recall: 'watch BANKNIFTY', 'learn: ...', 'recall: ...', 'forget: ...', 'diag'\n"
                "- Device: 'call my wife', 'play music youtube', 'apk gen: ...'"
            ),
            size_hint_y=None,
            halign="left",
            valign="top",
            text_size=(wrap_w, None),
            color=(0.95, 0.97, 0.99, 1),
            **font_kw,
        )
        self.output_label.bind(texture_size=self._update_output_height)
        Window.bind(width=self._on_window_width)
        self.scroll_view.add_widget(self.output_label)
        self.add_widget(self.scroll_view)

        # 8. Command Box & Execute Button
        self.prompt_input = TextInput(
            hint_text="Command JARVIS (e.g., 'paper buy 30000 in TATAMOTORS at 980', 'watch NIFTY', 'call my wife')...",
            size_hint_y=None,
            height=74,
            multiline=True,
            write_tab=False,
            background_color=(0.95, 0.96, 0.98, 1),
            foreground_color=(0.08, 0.10, 0.12, 1),
            hint_text_color=(0.35, 0.40, 0.45, 1),
            **font_kw,
        )
        self.add_widget(self.prompt_input)

        self.send_btn = Button(
            text="EXECUTE COMMAND / ASK JARVIS",
            size_hint_y=None,
            height=46,
            bold=True,
            background_normal="",
            background_color=(0.10, 0.64, 0.40, 1),
            **font_kw,
        )
        self.send_btn.bind(on_press=self.on_send_prompt)
        self.add_widget(self.send_btn)

        self._load_config()
        self._load_history()
        self._load_knowledge()
        self._load_paper_positions()
        self._sync_feed_pill()
        self._render_paper_pnl_ui()

        Clock.schedule_interval(self._live_paper_tick, 2.5)

    def _sync_feed_pill(self):
        angel = self.config_data.get("angel_one") or {}
        has_angel = bool(
            (angel.get("client_id") or "").strip()
            and (angel.get("api_key") or "").strip()
            and (angel.get("mpin") or "").strip()
            and (angel.get("totp_secret") or "").strip()
        )
        if has_angel:
            self.api_pill.text = "PAPER+FEED"
            self.api_pill.color = (0.30, 0.90, 1.0, 1)
        else:
            self.api_pill.text = "PAPER ONLY"
            self.api_pill.color = (0.20, 0.92, 0.55, 1)

    def _get_feed_client(self):
        angel = self.config_data.get("angel_one") or {}
        sig = (
            (angel.get("api_key") or "").strip(),
            (angel.get("client_id") or "").strip(),
            (angel.get("mpin") or "").strip(),
            (angel.get("totp_secret") or "").strip(),
        )
        if self._feed_client is None or self._feed_creds_sig != sig:
            self._feed_client = AngelOneFeedClient(angel, self._build_ssl_context(), self._log_error)
            self._feed_creds_sig = sig
        return self._feed_client

    def _sync_pnl_bg(self, instance, _value):
        try:
            self._pnl_bg_rect.pos = instance.pos
            self._pnl_bg_rect.size = instance.size
        except Exception:
            pass

    def _log_error(self, tag, detail):
        try:
            os.makedirs(os.path.dirname(self.crash_log_path), exist_ok=True)
            with open(self.crash_log_path, "a", encoding="utf-8") as f:
                f.write(f"[{tag}] {detail}\n")
        except Exception:
            pass

    def _on_window_width(self, _instance, width):
        try:
            self.output_label.text_size = (max(120, (width or 360) - 18), None)
        except Exception:
            pass

    def _update_output_height(self, instance, value):
        try:
            tex_h = value[1] if value and len(value) > 1 else 40
            sv_h = self.scroll_view.height or 180
            instance.height = max(sv_h, tex_h + 22)
            Clock.schedule_once(self._scroll_to_bottom, 0.05)
        except Exception:
            pass

    def _scroll_to_bottom(self, _dt):
        try:
            self.scroll_view.scroll_y = 0
        except Exception:
            pass

    def _load_config(self):
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.config_data["gemini_api_key"] = str(data.get("gemini_api_key", "") or "").strip()
                    if isinstance(data.get("contacts"), dict):
                        self.config_data["contacts"] = data["contacts"]
                    if isinstance(data.get("angel_one"), dict):
                        self.config_data["angel_one"].update(data["angel_one"])
            if self.config_data["gemini_api_key"]:
                self.api_key_input.text = self.config_data["gemini_api_key"]
                self.status_label.text = "Status: Gemini API Key loaded"
        except Exception as exc:
            self._log_error("LOAD_CFG", str(exc))

    def _save_config(self):
        try:
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.config_data, f, ensure_ascii=False)
            self._sync_feed_pill()
        except Exception as exc:
            self._log_error("SAVE_CFG", str(exc))

    def _load_history(self):
        try:
            if os.path.exists(self.history_path):
                with open(self.history_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    self.history = [
                        m for m in loaded[-14:]
                        if isinstance(m, dict) and m.get("role") in ("user", "model") and m.get("text")
                    ]
                    if self.history:
                        self.output_label.text = "\n\n".join(
                            f"{'You' if m['role'] == 'user' else 'JARVIS'}: {m['text']}"
                            for m in self.history
                        )
        except Exception as exc:
            self._log_error("LOAD_HIST", str(exc))

    def _save_history(self):
        try:
            os.makedirs(os.path.dirname(self.history_path), exist_ok=True)
            with open(self.history_path, "w", encoding="utf-8") as f:
                json.dump(self.history[-14:], f, ensure_ascii=False)
        except Exception as exc:
            self._log_error("SAVE_HIST", str(exc))

    def _load_knowledge(self):
        try:
            if os.path.exists(self.knowledge_path):
                with open(self.knowledge_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self.knowledge = [str(x) for x in data[-35:] if x]
        except Exception as exc:
            self._log_error("LOAD_KB", str(exc))

    def _save_knowledge_note(self, note):
        clean = str(note or "").strip()
        if not clean:
            return
        self.knowledge.append(clean)
        self.knowledge = self.knowledge[-35:]
        try:
            os.makedirs(os.path.dirname(self.knowledge_path), exist_ok=True)
            with open(self.knowledge_path, "w", encoding="utf-8") as f:
                json.dump(self.knowledge, f, ensure_ascii=False)
        except Exception as exc:
            self._log_error("SAVE_KB", str(exc))

    def _forget_knowledge_matching(self, query):
        q = str(query or "").strip().lower()
        if not q:
            return 0
        before = len(self.knowledge)
        self.knowledge = [x for x in self.knowledge if q not in x.lower()]
        removed = before - len(self.knowledge)
        if removed:
            try:
                os.makedirs(os.path.dirname(self.knowledge_path), exist_ok=True)
                with open(self.knowledge_path, "w", encoding="utf-8") as f:
                    json.dump(self.knowledge, f, ensure_ascii=False)
            except Exception as exc:
                self._log_error("FORGET_KB", str(exc))
        return removed

    def _load_paper_positions(self):
        try:
            if os.path.exists(self.paper_path):
                with open(self.paper_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self.paper_positions = [p for p in data if isinstance(p, dict)]
        except Exception as exc:
            self._log_error("LOAD_PAPER", str(exc))

    def _save_paper_positions(self):
        try:
            os.makedirs(os.path.dirname(self.paper_path), exist_ok=True)
            with open(self.paper_path, "w", encoding="utf-8") as f:
                json.dump(self.paper_positions[-25:], f, ensure_ascii=False)
        except Exception as exc:
            self._log_error("SAVE_PAPER", str(exc))

    def _position_pnl(self, pos):
        if pos.get("status") == "CLOSED" and pos.get("closed_pnl") is not None:
            return float(pos.get("closed_pnl", 0.0) or 0.0)
        side = pos.get("side", "BUY")
        entry = float(pos.get("entry_price", 100.0) or 100.0)
        ltp = float(pos.get("ltp", entry) or entry)
        qty = float(pos.get("qty", 1) or 1)
        if side == "SELL":
            return (entry - ltp) * qty
        return (ltp - entry) * qty

    def _check_position_alerts(self, pos, ltp):
        if pos.get("alert_triggered"):
            return None
        sl = pos.get("sl")
        tgt = pos.get("tgt")
        sym = pos.get("symbol", "SYMBOL")
        if sl is not None and ltp <= float(sl):
            pos["alert_triggered"] = True
            return f"ALERT {sym}: LTP {ltp:.2f} reached SL {float(sl):.2f}"
        if tgt is not None and ltp >= float(tgt):
            pos["alert_triggered"] = True
            return f"ALERT {sym}: LTP {ltp:.2f} reached Target {float(tgt):.2f}"
        return None

    def _render_paper_pnl_ui(self):
        open_pos = [p for p in self.paper_positions if p.get("status", "OPEN") == "OPEN"]
        closed_pos = [p for p in self.paper_positions if p.get("status") == "CLOSED"]
        unrealized_pnl = sum(self._position_pnl(p) for p in open_pos)
        realized_pnl = sum(float(p.get("closed_pnl", 0.0) or 0.0) for p in closed_pos)
        net_pnl = unrealized_pnl + realized_pnl

        if unrealized_pnl > 0.005:
            self.pnl_total_label.text = f"LIVE PAPER P&L: +₹{unrealized_pnl:,.2f}"
            self.pnl_total_label.color = (0.20, 0.96, 0.52, 1)
            self._pnl_bg_color.rgba = (0.07, 0.22, 0.14, 1)
        elif unrealized_pnl < -0.005:
            self.pnl_total_label.text = f"LIVE PAPER P&L: -₹{abs(unrealized_pnl):,.2f}"
            self.pnl_total_label.color = (1.0, 0.34, 0.34, 1)
            self._pnl_bg_color.rgba = (0.25, 0.08, 0.10, 1)
        else:
            self.pnl_total_label.text = "LIVE PAPER P&L: ₹0.00"
            self.pnl_total_label.color = (0.88, 0.92, 0.96, 1)
            self._pnl_bg_color.rgba = (0.11, 0.14, 0.19, 1)

        r_sign = "+" if realized_pnl >= 0 else "-"
        self.pnl_meta_label.text = f"{len(open_pos)} Open | R:{r_sign}₹{abs(realized_pnl):,.0f}"

        self.pos_box.clear_widgets()
        font_kw = {"font_name": self.font_name} if self.font_name else {}
        if not open_pos:
            n_sign = "+" if net_pnl >= 0 else "-"
            summary_txt = (
                f"No open paper trades (Net Realized: {n_sign}₹{abs(net_pnl):,.2f}). "
                "Say 'paper buy 25000 in NIFTY at 24500'"
            )
            lbl = Label(
                text=summary_txt,
                size_hint_y=None,
                height=22,
                halign="left",
                color=(0.65, 0.72, 0.80, 1),
                **font_kw,
            )
            lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], val[1])))
            self.pos_box.add_widget(lbl)
            return

        for p in open_pos[-4:]:
            pnl = self._position_pnl(p)
            sign = "+" if pnl >= 0 else "-"
            col = (0.22, 0.96, 0.54, 1) if pnl >= 0 else (1.0, 0.36, 0.36, 1)
            line = (
                f"{p.get('side')} {p.get('symbol')} | Cap ₹{float(p.get('capital', 0)):,.0f} | "
                f"Entry {float(p.get('entry_price', 0)):.2f} -> LTP {float(p.get('ltp', 0)):.2f} | "
                f"P&L {sign}₹{abs(pnl):,.2f}"
            )
            row_lbl = Label(
                text=line,
                size_hint_y=None,
                height=18,
                halign="left",
                bold=True,
                color=col,
                **font_kw,
            )
            row_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], val[1])))
            self.pos_box.add_widget(row_lbl)

    def _live_paper_tick(self, _dt):
        if self._tick_inflight:
            return
        open_pos = [p for p in self.paper_positions if p.get("status", "OPEN") == "OPEN"]
        if not open_pos:
            return
        self._tick_inflight = True
        threading.Thread(target=self._update_paper_ltp_worker, daemon=True).start()

    def _update_paper_ltp_worker(self):
        try:
            client = self._get_feed_client()
            changed = False
            alerts = []
            now_sec = int(time.time())
            for idx, p in enumerate(self.paper_positions):
                if p.get("status", "OPEN") != "OPEN":
                    continue
                entry = float(p.get("entry_price", 100.0) or 100.0)
                live_ltp = client.fetch_ltp(
                    p.get("symbol", "NIFTY"),
                    p.get("exchange", "NSE"),
                    p.get("token", "2885"),
                )
                if live_ltp and live_ltp > 0:
                    new_ltp = round(live_ltp, 2)
                else:
                    wave = (((now_sec + idx * 3) % 7) - 3) * 0.0018
                    new_ltp = round(max(0.05, entry * (1.0 + wave)), 2)
                p["ltp"] = new_ltp
                changed = True
                alert_txt = self._check_position_alerts(p, new_ltp)
                if alert_txt:
                    alerts.append(alert_txt)

            if changed:
                def _apply_ui(_dt):
                    self._render_paper_pnl_ui()
                    for a in alerts:
                        self._append_output(f"JARVIS: {a}")
                        self.status_label.text = f"Status: {a}"
                        self.device.speak(a)

                Clock.schedule_once(_apply_ui, 0)
        except Exception as exc:
            self._log_error("PAPER_TICK", str(exc))
        finally:
            self._tick_inflight = False

    def _parse_and_execute_paper_trade(self, text):
        lower = text.lower().strip()
        if "paper" not in lower:
            return False

        # Set dynamic SL / Target alert on open paper position
        if "alert" in lower:
            open_pos = [p for p in self.paper_positions if p.get("status", "OPEN") == "OPEN"]
            if not open_pos:
                self._append_output("JARVIS: Alert set karne ke liye koi open paper trade nahi hai.")
                return True
            m_sym = re.search(r"\b(?:paper\s+)?alert\s+([a-zA-Z0-9_-]{2,20})\b", lower)
            target_sym = m_sym.group(1).upper() if m_sym else None
            sl_m = re.search(r"\b(?:sl|stop|stoploss)\s*(\d+(?:\.\d+)?)\b", lower)
            tgt_m = re.search(r"\b(?:tgt|target|tp)\s*(\d+(?:\.\d+)?)\b", lower)
            sl_val = float(sl_m.group(1)) if sl_m else None
            tgt_val = float(tgt_m.group(1)) if tgt_m else None
            if sl_val is None and tgt_val is None:
                self._append_output(
                    "JARVIS: Use 'paper alert NIFTY sl 24350 tgt 24800'."
                )
                return True
            updated = 0
            for p in open_pos:
                if target_sym and str(p.get("symbol", "")).upper() != target_sym:
                    continue
                if sl_val is not None:
                    p["sl"] = sl_val
                if tgt_val is not None:
                    p["tgt"] = tgt_val
                p["alert_triggered"] = False
                updated += 1
            self._save_paper_positions()
            msg = f"Updated alert levels on {updated} paper trade(s) (SL={sl_val}, TGT={tgt_val})."
            self._append_output(f"JARVIS: {msg}")
            self.status_label.text = f"Status: {msg}"
            return True

        # Paper status / summary command
        if any(k in lower for k in ("status", "summary", "pnl", "report", "book")):
            open_pos = [p for p in self.paper_positions if p.get("status", "OPEN") == "OPEN"]
            closed_pos = [p for p in self.paper_positions if p.get("status") == "CLOSED"]
            u_pnl = sum(self._position_pnl(p) for p in open_pos)
            r_pnl = sum(float(p.get("closed_pnl", 0.0) or 0.0) for p in closed_pos)
            u_sign = "+" if u_pnl >= 0 else "-"
            r_sign = "+" if r_pnl >= 0 else "-"
            lines = [
                f"Paper Book -> Open: {len(open_pos)} | Closed: {len(closed_pos)}",
                f"Unrealized P&L: {u_sign}₹{abs(u_pnl):,.2f} | Realized P&L: {r_sign}₹{abs(r_pnl):,.2f}",
            ]
            for p in open_pos[-5:]:
                pnl = self._position_pnl(p)
                s = "+" if pnl >= 0 else "-"
                lines.append(
                    f"- {p.get('side')} {p.get('symbol')} | Qty {p.get('qty')} @ {float(p.get('entry_price', 0)):.2f} "
                    f"(LTP {float(p.get('ltp', 0)):.2f}) -> {s}₹{abs(pnl):,.2f}"
                )
            msg = "\n".join(lines)
            self._append_output(f"JARVIS:\n{msg}")
            self.status_label.text = f"Status: Open {len(open_pos)} | Unrealized {u_sign}₹{abs(u_pnl):,.2f}"
            return True

        # Close paper trade command
        if "close" in lower or "exit" in lower:
            open_pos = [p for p in self.paper_positions if p.get("status", "OPEN") == "OPEN"]
            if not open_pos:
                self._append_output("JARVIS: Koi open paper trade nahi hai.")
                return True
            target_sym = None
            m_sym = re.search(
                r"\b(?:paper\s+)?(?:close|exit)\s+(?:paper\s+)?([a-zA-Z0-9_-]{2,20})\b", lower
            )
            if m_sym and m_sym.group(1) not in ("all", "trade", "trades", "position", "positions"):
                target_sym = m_sym.group(1).upper()

            closed_pnl = 0.0
            closed_count = 0
            for p in open_pos:
                if target_sym and str(p.get("symbol", "")).upper() != target_sym:
                    continue
                pnl = self._position_pnl(p)
                p["status"] = "CLOSED"
                p["closed_pnl"] = round(pnl, 2)
                closed_pnl += pnl
                closed_count += 1

            self._save_paper_positions()
            self._render_paper_pnl_ui()
            sign = "+" if closed_pnl >= 0 else "-"
            summary = f"Closed {closed_count} paper trade(s) | Realized P&L: {sign}₹{abs(closed_pnl):,.2f}"
            self._append_output(f"JARVIS: {summary}")
            self.status_label.text = f"Status: {summary}"
            self.device.speak(summary)
            return True

        # Detect explicit BUY or SELL side accurately
        has_sell = bool(re.search(r"\b(?:sell|short)\b", lower))
        has_buy = bool(re.search(r"\b(?:buy|long)\b", lower))
        if has_sell and not has_buy:
            side = "SELL"
        elif has_buy and not has_sell:
            side = "BUY"
        else:
            self._append_output(
                "JARVIS: Specify 'buy' or 'sell' for paper trade (e.g., 'paper buy 25000 in NIFTY at 24500')."
            )
            return True

        price_match = re.search(r"(?:at|@|price)\s*(\d+(?:\.\d+)?)", lower)
        entry_price = float(price_match.group(1)) if price_match else 1000.0
        entry_price = max(1.0, entry_price)

        text_without_price = (
            re.sub(r"(?:at|@|price)\s*\d+(?:\.\d+)?", " ", lower) if price_match else lower
        )
        cap_match = re.search(
            r"(?:cap|capital|rs|₹|inr)\s*(\d+(?:\.\d+)?)\s*(k)?\b|\b(\d+(?:\.\d+)?)\s*(k)\b|\b(\d{3,}(?:\.\d+)?)\b",
            text_without_price,
        )
        if cap_match:
            if cap_match.group(1) is not None:
                capital = float(cap_match.group(1)) * (1000.0 if cap_match.group(2) == "k" else 1.0)
            elif cap_match.group(3) is not None:
                capital = float(cap_match.group(3)) * 1000.0
            else:
                capital = float(cap_match.group(5))
        else:
            capital = 10000.0
        capital = max(100.0, capital)

        sym_match = re.search(r"\b(?:in|for)\s+([a-zA-Z0-9_-]{2,20})\b", text)
        if sym_match:
            symbol = sym_match.group(1).upper()
        else:
            fallback_sym = re.search(
                r"\b(?:paper\s+)?(?:buy|long|sell|short)\s+(?:\d+(?:\.\d+)?k?\s+)?([a-zA-Z0-9_-]{2,20})\b",
                text,
            )
            candidate = fallback_sym.group(1).lower() if fallback_sym else ""
            if candidate and candidate not in ("cap", "capital", "rs", "inr", "at", "price"):
                symbol = candidate.upper()
            else:
                symbol = "NIFTY"

        qty = round(capital / entry_price, 2)
        pos = {
            "id": f"PT-{int(time.time())}",
            "side": side,
            "symbol": symbol,
            "exchange": "NSE",
            "token": "2885",
            "capital": capital,
            "entry_price": entry_price,
            "ltp": entry_price,
            "qty": qty,
            "status": "OPEN",
            "sl": None,
            "tgt": None,
            "alert_triggered": False,
        }
        self.paper_positions.append(pos)
        self._save_paper_positions()
        self._render_paper_pnl_ui()

        msg = (
            f"[PAPER TRADE OPENED - NO REAL ORDER] {side} {qty} {symbol} | "
            f"Capital: ₹{capital:,.2f} | Entry: {entry_price:.2f} | Live P&L active on top banner."
        )
        self._append_output(f"JARVIS: {msg}")
        self.status_label.text = f"Status: Paper {side} {symbol} active"
        self.device.speak(f"Paper {side} {symbol} open kar diya hai. Live P&L upar dikh raha hai.")
        return True

    def _trigger_symbol_scan(self, symbol):
        api_key = (self.config_data.get("gemini_api_key") or "").strip()
        clean_sym = re.sub(r"[^A-Za-z0-9_-]", "", str(symbol or "")).upper() or "NIFTY"
        if not api_key:
            self._append_output("Error: Save Gemini API Key first.")
            return
        self.send_btn.disabled = True
        self.status_label.text = f"Status: Scanning {clean_sym} structure & momentum..."
        prompt = (
            f"Scan {clean_sym} for Indian market (NSE/BSE/Index) momentum, volume, price action, "
            "and news context. Provide dynamic entry, stop-loss, and target zones based on market "
            "structure. No live order execution and no fixed 1% profit, 0.9% stop-loss, or 5x leverage."
        )
        self._append_output(f"You: {prompt}")
        snap_hist = list(self.history[-6:]) + [{"role": "user", "text": prompt}]
        threading.Thread(
            target=self._call_gemini_worker, args=(api_key, prompt, snap_hist), daemon=True
        ).start()

    def _show_diagnostics(self):
        has_crash = os.path.exists(self.crash_log_path) and os.path.getsize(self.crash_log_path) > 0
        open_cnt = sum(1 for p in self.paper_positions if p.get("status", "OPEN") == "OPEN")
        closed_cnt = sum(1 for p in self.paper_positions if p.get("status") == "CLOSED")
        contacts_cnt = len(self.config_data.get("contacts") or {})
        has_gemini = bool((self.config_data.get("gemini_api_key") or "").strip())
        has_angel = self._get_feed_client().has_credentials()
        diag_text = (
            f"Diagnostics (v{__version__}):\n"
            f"- Gemini Key: {'Set' if has_gemini else 'Missing'} | Angel Feed: {'Configured' if has_angel else 'Not Set'}\n"
            f"- Paper Trades: {open_cnt} Open, {closed_cnt} Closed | Knowledge Notes: {len(self.knowledge)} | Contacts: {contacts_cnt}\n"
            f"- Crash Log: {'Present (' + self.crash_log_path + ')' if has_crash else 'Clean'}"
        )
        self._append_output(f"JARVIS:\n{diag_text}")
        self.status_label.text = "Status: Diagnostics shown"

    def on_save_gemini_key(self, _instance):
        try:
            key = (self.api_key_input.text or "").strip()
            self.config_data["gemini_api_key"] = key
            self._save_config()
            msg = "Gemini API Key saved" if key else "Gemini API Key cleared"
            self.status_label.text = f"Status: {msg}"
            self.device.speak(msg)
        except Exception as exc:
            self._log_error("SAVE_KEY", str(exc))

    def on_save_setup_item(self, _instance):
        raw = (self.cfg_input.text or "").strip()
        if not raw:
            return
        try:
            if raw.lower().startswith("angel:"):
                parts = raw[6:].split("|")
                if len(parts) < 4:
                    self._append_output("Format: angel:api_key|client_id|mpin|totp_secret")
                    return
                self.config_data["angel_one"] = {
                    "api_key": parts[0].strip(),
                    "client_id": parts[1].strip(),
                    "mpin": parts[2].strip(),
                    "totp_secret": parts[3].strip(),
                }
                self._save_config()
                self.cfg_input.text = ""
                self.status_label.text = "Status: Angel One SmartAPI credentials saved"
                self._append_output("System: Angel One credentials saved for live market feed.")
                return

            if "=" in raw:
                k, v = raw.split("=", 1)
                clean_k = k.strip().lower()
                clean_v = re.sub(r"[^0-9+]", "", v)
                if clean_k and clean_v:
                    self.config_data["contacts"][clean_k] = clean_v
                    self._save_config()
                    self.cfg_input.text = ""
                    self.status_label.text = f"Status: Saved '{clean_k}'"
                    self._append_output(f"System: Contact '{clean_k}' -> {clean_v} saved.")
                    return

            self._append_output("Use 'wife=98XXXXXXXX' or 'angel:api_key|client_id|mpin|totp_secret'.")
        except Exception as exc:
            self._log_error("SAVE_SETUP", str(exc))

    def _start_youtube_mood_prompt(self):
        self.pending_youtube_mood = True
        msg = "Kis mood ka song sunna pasand karenge? (e.g., calm/chill, energetic, romantic, lofi)"
        self._append_output(f"JARVIS: {msg}")
        self.status_label.text = "Status: Waiting for YouTube mood..."
        self.device.speak("Kis mood ka song sunna pasand karenge?")

    def _handle_call_command(self, text):
        num_match = re.search(r"(\+?\d[\d\s-]{7,14}\d)", text)
        if num_match:
            _, msg = self.device.make_call(num_match.group(1))
            self._append_output(f"JARVIS: {msg}")
            self.status_label.text = f"Status: {msg}"
            self.device.speak(msg)
            return True

        lower = text.lower()
        for name, number in (self.config_data.get("contacts") or {}).items():
            if name.lower() in lower:
                _, msg = self.device.make_call(number)
                self._append_output(f"JARVIS: {msg}")
                self.status_label.text = f"Status: {msg}"
                self.device.speak(msg)
                return True

        if "wife" in lower:
            msg = "Wife ka number save nahi hai. Setup box me 'wife=98XXXXXXXX' likhkar Save Setup dabayein."
            self._append_output(f"JARVIS: {msg}")
            self.status_label.text = "Status: Save wife number first"
            self.device.speak("Wife ka number save nahi hai.")
            return True
        return False

    def _generate_apk_blueprint(self, topic=None):
        clean_topic = (topic or self.prompt_input.text or "").strip()
        if not topic:
            self.prompt_input.text = ""
        if not clean_topic:
            clean_topic = "Custom Kivy Android App with Dynamic Market Scanner"
        out = (
            f"APK Blueprint -> {clean_topic}\n"
            "- buildozer.spec: requirements = python3,kivy,urllib3,certifi | "
            "android.permissions = INTERNET,CALL_PHONE | android.api = 33 | android.minapi = 21\n"
            "- main.py: Non-blocking threads, paper trade ledger, dynamic levels (no auto-trade, no fixed 1%/0.9%/5x)\n"
            "- Workflow: Ubuntu-22.04, Python 3.11, Java 17, Buildozer 1.6.0"
        )
        self._append_output(f"JARVIS:\n{out}")
        self.status_label.text = "Status: APK Blueprint ready"

    def on_pro_market_scan(self):
        api_key = (self.config_data.get("gemini_api_key") or "").strip()
        if not api_key:
            self._append_output("Error: Save Gemini API Key first.")
            return
        self.send_btn.disabled = True
        self.status_label.text = "Status: Scanning market momentum, volume & news..."
        prompt = (
            "Perform a professional NSE/BSE & NIFTY/BANKNIFTY/FINNIFTY market scan and research brief. "
            "Highlight momentum, volume triggers, key news themes, dynamic entry/stop-loss/target zones, "
            "and risk notes. No live order execution and no fixed 1% profit, 0.9% stop-loss, or 5x leverage."
        )
        self._append_output(f"You: {prompt}")
        snap_hist = list(self.history[-6:]) + [{"role": "user", "text": prompt}]
        threading.Thread(
            target=self._call_gemini_worker, args=(api_key, prompt, snap_hist), daemon=True
        ).start()

    def on_clear_chat(self, _instance):
        self.history = []
        self.pending_youtube_mood = False
        self.output_label.text = "Chat cleared."
        self.status_label.text = "Status: Chat cleared"
        try:
            if os.path.exists(self.history_path):
                os.remove(self.history_path)
        except Exception:
            pass

    def on_send_prompt(self, _instance):
        try:
            prompt = (self.prompt_input.text or "").strip()
            api_key = (self.api_key_input.text or "").strip()
            if api_key and api_key != self.config_data.get("gemini_api_key"):
                self.config_data["gemini_api_key"] = api_key
                self._save_config()

            if not prompt:
                self._append_output("Error: Type a command or message first.")
                return

            self.prompt_input.text = ""
            self._append_output(f"You: {prompt}")

            if self.pending_youtube_mood:
                self.pending_youtube_mood = False
                _, yt_msg = self.device.play_youtube_for_mood(prompt)
                self._append_output(f"JARVIS: {yt_msg}")
                self.status_label.text = f"Status: {yt_msg}"
                self.device.speak(yt_msg)
                return

            lower = prompt.lower().strip()

            if lower in ("diag", "diagnostics", "health"):
                self._show_diagnostics()
                return

            if self._parse_and_execute_paper_trade(prompt):
                return

            m_watch = re.match(r"^(?:watch|scan)\s+([a-zA-Z0-9_-]{2,20})\b", lower)
            if m_watch and m_watch.group(1) not in ("nse", "bse", "market", "momentum"):
                self._trigger_symbol_scan(m_watch.group(1))
                return

            has_media_word = bool(re.search(r"\b(?:music|gaana|song|songs)\b", lower))
            if ("youtube" in lower and has_media_word) or re.match(
                r"^play\b.*\b(?:music|gaana|song|songs)\b", lower
            ):
                self._start_youtube_mood_prompt()
                return

            if lower.startswith("call ") or lower.startswith("phone ") or "call my " in lower:
                if self._handle_call_command(prompt):
                    return

            if lower.startswith("learn:") or lower.startswith("seekho:") or lower.startswith("sikho:"):
                note = prompt.split(":", 1)[1].strip() if ":" in prompt else prompt
                self._save_knowledge_note(note)
                msg = f"Learned & saved: {note}"
                self._append_output(f"JARVIS: {msg}")
                self.status_label.text = f"Status: Knowledge updated ({len(self.knowledge)})"
                self.device.speak("Maine yeh baat learn karke save kar li hai.")
                return

            if lower.startswith("recall:") or lower.startswith("yaad:"):
                q = prompt.split(":", 1)[1].strip().lower() if ":" in prompt else ""
                matches = [x for x in self.knowledge if not q or q in x.lower()]
                if matches:
                    out = "Saved Notes:\n" + "\n".join(f"- {m}" for m in matches[-10:])
                else:
                    out = "Koi matching saved note nahi mila."
                self._append_output(f"JARVIS:\n{out}")
                self.status_label.text = f"Status: Recalled {len(matches)} note(s)"
                return

            if lower.startswith("forget:") or lower.startswith("bhool:"):
                q = prompt.split(":", 1)[1].strip() if ":" in prompt else ""
                removed = self._forget_knowledge_matching(q)
                msg = f"Removed {removed} matching note(s)." if removed else "No matching note found."
                self._append_output(f"JARVIS: {msg}")
                self.status_label.text = f"Status: {msg}"
                return

            if "apk" in lower and ("bana" in lower or "build" in lower or "create" in lower or "gen" in lower):
                self._generate_apk_blueprint(topic=prompt)
                return

            if not api_key:
                self._append_output("Error: Enter and save Gemini API Key first.")
                return

            self.send_btn.disabled = True
            self.status_label.text = "Status: Analyzing..."
            snap_hist = list(self.history[-8:])
            snap_hist.append({"role": "user", "text": prompt})
            threading.Thread(
                target=self._call_gemini_worker, args=(api_key, prompt, snap_hist), daemon=True
            ).start()
        except Exception as exc:
            self._log_error("SEND_PROMPT", f"{exc}\n{traceback.format_exc()}")
            self.send_btn.disabled = False
            self.status_label.text = "Status: UI Error"
            self._append_output(f"Error: {exc}")

    @staticmethod
    def _build_ssl_context():
        try:
            import certifi  # type: ignore

            return ssl.create_default_context(cafile=certifi.where())
        except Exception:
            try:
                return ssl.create_default_context()
            except Exception:
                return None

    def _call_gemini_worker(self, api_key, prompt, snap_hist):
        try:
            kb_block = ""
            if self.knowledge:
                kb_block = "\n\nSaved Knowledge:\n" + "\n".join(f"- {x}" for x in self.knowledge[-10:])

            open_pos = [p for p in self.paper_positions if p.get("status", "OPEN") == "OPEN"]
            pos_summary = ""
            if open_pos:
                pos_summary = "\n\nActive Paper Positions:\n" + "\n".join(
                    f"- {p.get('side')} {p.get('symbol')} cap=₹{p.get('capital')} entry={p.get('entry_price')} ltp={p.get('ltp')} pnl={self._position_pnl(p):.2f}"
                    for p in open_pos[-5:]
                )

            contents = [{"role": m["role"], "parts": [{"text": m["text"]}]} for m in snap_hist]
            payload = {
                "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION + kb_block + pos_summary}]},
                "contents": contents,
            }
            url = f"{GEMINI_ENDPOINT}?key={api_key}"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            ssl_ctx = self._build_ssl_context()
            kwargs = {"timeout": 40}
            if ssl_ctx is not None:
                kwargs["context"] = ssl_ctx

            with urllib.request.urlopen(req, **kwargs) as resp:
                parsed = json.loads(resp.read().decode("utf-8", errors="replace"))
                reply = self._extract_text(parsed)

            Clock.schedule_once(lambda _dt, p=prompt, r=reply: self._on_reply_success(p, r), 0)
        except urllib.error.HTTPError as http_err:
            detail = ""
            try:
                detail = http_err.read().decode("utf-8", errors="replace")[:350]
            except Exception:
                detail = str(http_err)
            msg = f"HTTP {http_err.code}: {detail}"
            self._log_error("HTTP_ERR", msg)
            Clock.schedule_once(lambda _dt, m=msg: self._on_reply_error(m), 0)
        except Exception as exc:
            self._log_error("WORKER_ERR", f"{exc}\n{traceback.format_exc()}")
            Clock.schedule_once(lambda _dt, m=str(exc): self._on_reply_error(m), 0)

    @staticmethod
    def _extract_text(parsed):
        if not isinstance(parsed, dict):
            return "Invalid response from Gemini."
        candidates = parsed.get("candidates") or []
        if not candidates:
            return "No response received from Gemini."
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        texts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text")]
        return "\n".join(texts).strip() or "Empty response."

    def _on_reply_success(self, prompt, reply_text):
        try:
            self.send_btn.disabled = False
            self.status_label.text = "Status: Ready"
            self.history.append({"role": "user", "text": prompt})
            self.history.append({"role": "model", "text": reply_text})
            self._save_history()
            self._append_output(f"JARVIS: {reply_text}")
            self.device.speak(reply_text)
        except Exception as exc:
            self._log_error("UI_SUCCESS", str(exc))

    def _on_reply_error(self, error_msg):
        try:
            self.send_btn.disabled = False
            self.status_label.text = "Status: Error"
            self._append_output(f"Error: {error_msg}")
        except Exception as exc:
            self._log_error("UI_ERROR", str(exc))

    def _append_output(self, line):
        try:
            safe_line = str(line or "")
            current = self.output_label.text or ""
            self.output_label.text = f"{current}\n\n{safe_line}" if current else safe_line
        except Exception as exc:
            self._log_error("APPEND_ERR", str(exc))


class JarvisOmegaApp(App):
    def build(self):
        Window.clearcolor = (0.05, 0.07, 0.10, 1)
        font_name = pick_system_font()
        base = self.user_data_dir
        return JarvisOmegaDashboard(
            config_path=os.path.join(base, "jarvis_config.json"),
            history_path=os.path.join(base, "jarvis_chat_history.json"),
            knowledge_path=os.path.join(base, "jarvis_knowledge.json"),
            paper_path=os.path.join(base, "jarvis_paper_trades.json"),
            crash_log_path=os.path.join(base, "jarvis_crash.log"),
            font_name=font_name,
        )


if __name__ == "__main__":
    JarvisOmegaApp().run()
