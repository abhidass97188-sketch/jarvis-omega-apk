import json
import os
import ssl
import threading
import traceback
import urllib.error
import urllib.request

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput

__version__ = "3.0.0"
GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_ENDPOINT = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent"
)

SYSTEM_INSTRUCTION = (
    "You are JARVIS OMEGA v3.0, a text-based personal assistant and Indian stock market "
    "research/scanner analyst for NSE/BSE equities and indices (NIFTY, BANKNIFTY, FINNIFTY). "
    "Reply clearly and concisely in the user's language (Hindi, Hinglish, or English). "
    "When asked about market scanning, momentum, volume, news, or intraday/swing levels, "
    "provide structured analysis with dynamic support/resistance, invalidation, and risk context. "
    "NEVER place or execute live trades, and NEVER enforce fixed 1% profit, 0.9% stop-loss, "
    "or 5x leverage rules unless dynamically reasoned as market structure context."
)


def pick_system_font():
    candidates = [
        "/system/fonts/NotoSansDevanagari-Regular.ttf",
        "/system/fonts/Roboto-Regular.ttf",
        "/system/fonts/DroidSans.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


class JarvisOmegaRoot(BoxLayout):
    def __init__(self, config_path, history_path, crash_log_path, font_name=None, **kwargs):
        super().__init__(orientation="vertical", padding=10, spacing=8, **kwargs)
        self.config_path = config_path
        self.history_path = history_path
        self.crash_log_path = crash_log_path
        self.font_name = font_name
        self.history = []

        font_kw = {"font_name": self.font_name} if self.font_name else {}

        # Header
        self.header_label = Label(
            text="JARVIS OMEGA v3.0 | ASSISTANT & SCANNER",
            size_hint_y=None,
            height=38,
            bold=True,
            color=(0.35, 0.88, 1.0, 1),
            **font_kw,
        )
        self.add_widget(self.header_label)

        # API Key bar
        key_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=44, spacing=8)
        self.api_key_input = TextInput(
            hint_text="Enter Gemini API Key",
            password=True,
            multiline=False,
            write_tab=False,
            background_color=(0.14, 0.16, 0.21, 1),
            foreground_color=(1, 1, 1, 1),
            hint_text_color=(0.65, 0.72, 0.80, 1),
            **font_kw,
        )
        save_btn = Button(
            text="Save Key",
            size_hint_x=None,
            width=102,
            background_normal="",
            background_color=(0.14, 0.54, 0.85, 1),
            **font_kw,
        )
        save_btn.bind(on_press=self.on_save_key)
        key_row.add_widget(self.api_key_input)
        key_row.add_widget(save_btn)
        self.add_widget(key_row)

        # Quick action presets (text-only, no auto-trade, no fixed 1%/0.9%/5x)
        preset_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=38, spacing=6)
        scan_btn = Button(
            text="NSE/BSE Scan",
            background_normal="",
            background_color=(0.18, 0.24, 0.34, 1),
            **font_kw,
        )
        scan_btn.bind(
            on_press=lambda _btn: self._trigger_preset(
                "Scan high-momentum, high-volume NSE/BSE stocks and key news triggers with "
                "dynamic support, resistance, and risk levels (information/analysis only)."
            )
        )
        idx_btn = Button(
            text="Indices View",
            background_normal="",
            background_color=(0.18, 0.24, 0.34, 1),
            **font_kw,
        )
        idx_btn.bind(
            on_press=lambda _btn: self._trigger_preset(
                "Give a structured market structure and dynamic levels overview for "
                "NIFTY, BANKNIFTY, and FINNIFTY (information/analysis only)."
            )
        )
        clear_btn = Button(
            text="Clear Chat",
            size_hint_x=None,
            width=96,
            background_normal="",
            background_color=(0.55, 0.20, 0.24, 1),
            **font_kw,
        )
        clear_btn.bind(on_press=self.on_clear_chat)
        preset_row.add_widget(scan_btn)
        preset_row.add_widget(idx_btn)
        preset_row.add_widget(clear_btn)
        self.add_widget(preset_row)

        # Status bar
        self.status_label = Label(
            text="Status: Ready",
            size_hint_y=None,
            height=26,
            halign="left",
            valign="middle",
            color=(0.75, 0.84, 0.92, 1),
            **font_kw,
        )
        self.status_label.bind(size=self._update_status_text_size)
        self.add_widget(self.status_label)

        # Scrollable chat output
        self.scroll_view = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        wrap_w = max(120, (Window.width or 360) - 24)
        self.output_label = Label(
            text="JARVIS OMEGA v3.0 ready.\nSave your Gemini API Key and start chatting or scanning.",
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

        # Message input box
        self.prompt_input = TextInput(
            hint_text="Type message or market query for JARVIS...",
            size_hint_y=None,
            height=88,
            multiline=True,
            write_tab=False,
            background_color=(0.95, 0.96, 0.98, 1),
            foreground_color=(0.08, 0.10, 0.12, 1),
            hint_text_color=(0.35, 0.40, 0.45, 1),
            **font_kw,
        )
        self.add_widget(self.prompt_input)

        # Send button
        self.send_btn = Button(
            text="Send to JARVIS",
            size_hint_y=None,
            height=52,
            bold=True,
            background_normal="",
            background_color=(0.12, 0.65, 0.42, 1),
            **font_kw,
        )
        self.send_btn.bind(on_press=self.on_send_prompt)
        self.add_widget(self.send_btn)

        self._load_saved_key()
        self._load_history()

    def _log_error(self, tag, detail):
        try:
            os.makedirs(os.path.dirname(self.crash_log_path), exist_ok=True)
            with open(self.crash_log_path, "a", encoding="utf-8") as f:
                f.write(f"[{tag}] {detail}\n")
        except Exception:
            pass

    def _update_status_text_size(self, instance, value):
        try:
            instance.text_size = (max(50, value[0]), max(20, value[1]))
        except Exception:
            pass

    def _on_window_width(self, _instance, width):
        try:
            wrap_w = max(120, (width or 360) - 24)
            self.output_label.text_size = (wrap_w, None)
        except Exception:
            pass

    def _update_output_height(self, instance, value):
        try:
            tex_h = value[1] if value and len(value) > 1 else 40
            sv_h = self.scroll_view.height or 200
            instance.height = max(sv_h, tex_h + 24)
            Clock.schedule_once(self._scroll_to_bottom, 0.05)
        except Exception:
            pass

    def _scroll_to_bottom(self, _dt):
        try:
            self.scroll_view.scroll_y = 0
        except Exception:
            pass

    def _load_saved_key(self):
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                key = str(data.get("gemini_api_key", "") or "").strip()
                if key:
                    self.api_key_input.text = key
                    self.status_label.text = "Status: Gemini API Key loaded"
                else:
                    self.status_label.text = "Status: Enter Gemini API Key"
            else:
                self.status_label.text = "Status: Enter Gemini API Key"
        except Exception as exc:
            self._log_error("LOAD_KEY", f"{exc}\n{traceback.format_exc()}")
            self.status_label.text = "Status: Key load warning"

    def _load_history(self):
        try:
            if os.path.exists(self.history_path):
                with open(self.history_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    self.history = [
                        item for item in loaded[-16:]
                        if isinstance(item, dict) and item.get("role") in ("user", "model") and item.get("text")
                    ]
                    if self.history:
                        lines = [
                            f"{'You' if m['role'] == 'user' else 'JARVIS'}: {m['text']}"
                            for m in self.history
                        ]
                        self.output_label.text = "\n\n".join(lines)
        except Exception as exc:
            self._log_error("LOAD_HISTORY", f"{exc}\n{traceback.format_exc()}")

    def _save_history(self):
        try:
            os.makedirs(os.path.dirname(self.history_path), exist_ok=True)
            with open(self.history_path, "w", encoding="utf-8") as f:
                json.dump(self.history[-16:], f, ensure_ascii=False)
        except Exception as exc:
            self._log_error("SAVE_HISTORY", f"{exc}\n{traceback.format_exc()}")

    def on_clear_chat(self, _instance):
        self.history = []
        self.output_label.text = "Chat cleared. Ready for new prompt."
        self.status_label.text = "Status: Chat cleared"
        try:
            if os.path.exists(self.history_path):
                os.remove(self.history_path)
        except Exception:
            pass

    def _trigger_preset(self, preset_prompt):
        self.prompt_input.text = preset_prompt
        self.on_send_prompt(None)

    def on_save_key(self, _instance):
        try:
            key = (self.api_key_input.text or "").strip()
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump({"gemini_api_key": key}, f)
            self.status_label.text = (
                "Status: Gemini API Key saved locally" if key else "Status: API Key cleared"
            )
        except Exception as exc:
            self._log_error("SAVE_KEY", f"{exc}\n{traceback.format_exc()}")
            self.status_label.text = f"Status: Save error ({exc})"

    def on_send_prompt(self, _instance):
        try:
            prompt = (self.prompt_input.text or "").strip()
            api_key = (self.api_key_input.text or "").strip()

            if not api_key:
                self._append_output("Error: Please enter and save your Gemini API Key first.")
                return

            if not prompt:
                self._append_output("Error: Please type a message first.")
                return

            self.prompt_input.text = ""
            self.send_btn.disabled = True
            self.status_label.text = "Status: Thinking..."
            self._append_output(f"You: {prompt}")

            snapshot_history = list(self.history[-10:])
            snapshot_history.append({"role": "user", "text": prompt})

            threading.Thread(
                target=self._call_gemini_worker,
                args=(api_key, prompt, snapshot_history),
                daemon=True,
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

    def _call_gemini_worker(self, api_key, prompt, snapshot_history):
        try:
            contents = [
                {
                    "role": item["role"],
                    "parts": [{"text": item["text"]}],
                }
                for item in snapshot_history
            ]

            payload = {
                "systemInstruction": {
                    "parts": [{"text": SYSTEM_INSTRUCTION}]
                },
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
            open_kwargs = {"timeout": 40}
            if ssl_ctx is not None:
                open_kwargs["context"] = ssl_ctx

            with urllib.request.urlopen(req, **open_kwargs) as resp:
                raw_body = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw_body)
                reply_text = self._extract_text(parsed)

            Clock.schedule_once(
                lambda dt, p=prompt, r=reply_text: self._on_reply_success(p, r),
                0,
            )
        except urllib.error.HTTPError as http_err:
            detail = ""
            try:
                detail = http_err.read().decode("utf-8", errors="replace")[:350]
            except Exception:
                detail = str(http_err)
            msg = f"HTTP {http_err.code}: {detail}"
            self._log_error("HTTP_ERROR", msg)
            Clock.schedule_once(lambda dt, m=msg: self._on_reply_error(m), 0)
        except Exception as exc:
            err_detail = f"{exc}\n{traceback.format_exc()}"
            self._log_error("WORKER_ERROR", err_detail)
            Clock.schedule_once(lambda dt, m=str(exc): self._on_reply_error(m), 0)

    @staticmethod
    def _extract_text(parsed):
        if not isinstance(parsed, dict):
            return "Invalid response format from Gemini."
        candidates = parsed.get("candidates") or []
        if not candidates:
            prompt_fb = parsed.get("promptFeedback") or {}
            block_reason = prompt_fb.get("blockReason")
            if block_reason:
                return f"Response blocked ({block_reason})."
            return "No response received from Gemini."
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        texts = [
            str(p.get("text", ""))
            for p in parts
            if isinstance(p, dict) and p.get("text")
        ]
        return "\n".join(texts).strip() or "Empty response received from Gemini."

    def _on_reply_success(self, prompt, reply_text):
        try:
            self.send_btn.disabled = False
            self.status_label.text = "Status: Ready"
            self.history.append({"role": "user", "text": prompt})
            self.history.append({"role": "model", "text": reply_text})
            self._save_history()
            self._append_output(f"JARVIS: {reply_text}")
        except Exception as exc:
            self._log_error("UI_SUCCESS", f"{exc}\n{traceback.format_exc()}")

    def _on_reply_error(self, error_msg):
        try:
            self.send_btn.disabled = False
            self.status_label.text = "Status: Error"
            self._append_output(f"Error: {error_msg}")
        except Exception as exc:
            self._log_error("UI_ERROR", f"{exc}\n{traceback.format_exc()}")

    def _append_output(self, line):
        try:
            safe_line = str(line or "")
            current = self.output_label.text or ""
            self.output_label.text = f"{current}\n\n{safe_line}" if current else safe_line
        except Exception as exc:
            self._log_error("APPEND_OUTPUT", f"{exc}\n{traceback.format_exc()}")


class JarvisOmegaApp(App):
    def build(self):
        Window.clearcolor = (0.06, 0.08, 0.11, 1)
        font_name = pick_system_font()
        config_path = os.path.join(self.user_data_dir, "jarvis_config.json")
        history_path = os.path.join(self.user_data_dir, "jarvis_chat_history.json")
        crash_log_path = os.path.join(self.user_data_dir, "jarvis_crash.log")
        return JarvisOmegaRoot(
            config_path=config_path,
            history_path=history_path,
            crash_log_path=crash_log_path,
            font_name=font_name,
        )


if __name__ == "__main__":
    JarvisOmegaApp().run()
