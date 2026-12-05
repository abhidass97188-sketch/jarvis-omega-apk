import json
import os
import threading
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

__version__ = "2.0.0"
GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_ENDPOINT = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent"
)

SYSTEM_INSTRUCTION = (
    "You are JARVIS OMEGA, a text-based assistant. "
    "Provide clear, concise, and practical answers in the language the user writes in. "
    "For Indian stock market (NSE/BSE, NIFTY, BANKNIFTY, FINNIFTY) or market scanner queries, "
    "provide information, momentum/volume/news context, and dynamic levels when asked, "
    "and never execute live trades or enforce fixed 1% profit, 0.9% stop-loss, or 5x leverage targets."
)


class JarvisOmegaRoot(BoxLayout):
    def __init__(self, config_path, **kwargs):
        super().__init__(orientation="vertical", padding=12, spacing=10, **kwargs)
        self.config_path = config_path

        # Top header
        self.header_label = Label(
            text="JARVIS OMEGA | TEXT CONSOLE",
            size_hint_y=None,
            height=42,
            bold=True,
            color=(0.35, 0.85, 1.0, 1),
        )
        self.add_widget(self.header_label)

        # API Key row (saved locally in app storage, never hardcoded)
        key_row = BoxLayout(orientation="horizontal", size_hint_y=None, height=46, spacing=8)
        self.api_key_input = TextInput(
            hint_text="Enter Gemini API Key",
            password=True,
            multiline=False,
            write_tab=False,
            background_color=(0.14, 0.16, 0.20, 1),
            foreground_color=(1, 1, 1, 1),
            hint_text_color=(0.65, 0.70, 0.78, 1),
        )
        save_btn = Button(
            text="Save Key",
            size_hint_x=None,
            width=110,
            background_normal="",
            background_color=(0.15, 0.55, 0.85, 1),
        )
        save_btn.bind(on_press=self.on_save_key)
        key_row.add_widget(self.api_key_input)
        key_row.add_widget(save_btn)
        self.add_widget(key_row)

        # Status bar
        self.status_label = Label(
            text="Status: Ready",
            size_hint_y=None,
            height=28,
            halign="left",
            valign="middle",
            color=(0.75, 0.82, 0.90, 1),
        )
        self.status_label.bind(size=self._update_status_text_size)
        self.add_widget(self.status_label)

        # Scrollable output area
        self.scroll_view = ScrollView(size_hint=(1, 1), do_scroll_x=False)
        self.output_label = Label(
            text="JARVIS OMEGA initialized.\nSave your Gemini API Key above and type your prompt below.",
            size_hint_y=None,
            halign="left",
            valign="top",
            text_size=(Window.width - 24, None),
            color=(0.95, 0.96, 0.98, 1),
        )
        self.output_label.bind(texture_size=self._update_output_height)
        Window.bind(width=self._on_window_width)
        self.scroll_view.add_widget(self.output_label)
        self.add_widget(self.scroll_view)

        # Prompt input box
        self.prompt_input = TextInput(
            hint_text="Type message for JARVIS...",
            size_hint_y=None,
            height=96,
            multiline=True,
            write_tab=False,
            background_color=(0.95, 0.96, 0.98, 1),
            foreground_color=(0.08, 0.10, 0.12, 1),
            hint_text_color=(0.35, 0.40, 0.45, 1),
        )
        self.add_widget(self.prompt_input)

        # Send button
        self.send_btn = Button(
            text="Send to JARVIS",
            size_hint_y=None,
            height=54,
            bold=True,
            background_normal="",
            background_color=(0.12, 0.65, 0.42, 1),
        )
        self.send_btn.bind(on_press=self.on_send_prompt)
        self.add_widget(self.send_btn)

        self._load_saved_key()

    def _update_status_text_size(self, instance, value):
        instance.text_size = (value[0], value[1])

    def _on_window_width(self, instance, width):
        self.output_label.text_size = (max(100, width - 24), None)

    def _update_output_height(self, instance, value):
        instance.height = max(self.scroll_view.height, value[1] + 20)
        Clock.schedule_once(lambda dt: setattr(self.scroll_view, "scroll_y", 0), 0.05)

    def _load_saved_key(self):
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                key = data.get("gemini_api_key", "").strip()
                if key:
                    self.api_key_input.text = key
                    self.status_label.text = "Status: Gemini API Key loaded"
                else:
                    self.status_label.text = "Status: Enter Gemini API Key"
            else:
                self.status_label.text = "Status: Enter Gemini API Key"
        except Exception as exc:
            self.status_label.text = f"Status: Config read error ({exc})"

    def on_save_key(self, _instance):
        key = self.api_key_input.text.strip()
        try:
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump({"gemini_api_key": key}, f)
            if key:
                self.status_label.text = "Status: Gemini API Key saved locally"
            else:
                self.status_label.text = "Status: API Key cleared"
        except Exception as exc:
            self.status_label.text = f"Status: Failed to save key ({exc})"

    def on_send_prompt(self, _instance):
        prompt = self.prompt_input.text.strip()
        api_key = self.api_key_input.text.strip()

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

        threading.Thread(
            target=self._call_gemini_worker,
            args=(api_key, prompt),
            daemon=True,
        ).start()

    def _call_gemini_worker(self, api_key, prompt):
        payload = {
            "systemInstruction": {
                "parts": [{"text": SYSTEM_INSTRUCTION}]
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": prompt}],
                }
            ],
        }

        url = f"{GEMINI_ENDPOINT}?key={api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw_body = resp.read().decode("utf-8")
                parsed = json.loads(raw_body)
                reply_text = self._extract_text(parsed)
            Clock.schedule_once(lambda dt: self._on_reply_success(reply_text), 0)
        except urllib.error.HTTPError as http_err:
            detail = ""
            try:
                detail = http_err.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                detail = str(http_err)
            Clock.schedule_once(
                lambda dt: self._on_reply_error(f"HTTP {http_err.code}: {detail}"),
                0,
            )
        except Exception as exc:
            Clock.schedule_once(lambda dt: self._on_reply_error(str(exc)), 0)

    @staticmethod
    def _extract_text(parsed):
        candidates = parsed.get("candidates") or []
        if not candidates:
            return "No response received from Gemini."
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
        return "\n".join(texts).strip() or "Empty response received from Gemini."

    def _on_reply_success(self, reply_text):
        self.send_btn.disabled = False
        self.status_label.text = "Status: Ready"
        self._append_output(f"JARVIS: {reply_text}")

    def _on_reply_error(self, error_msg):
        self.send_btn.disabled = False
        self.status_label.text = "Status: Connection Error"
        self._append_output(f"Error: {error_msg}")

    def _append_output(self, line):
        current = self.output_label.text
        self.output_label.text = f"{current}\n\n{line}" if current else line


class JarvisOmegaApp(App):
    def build(self):
        Window.clearcolor = (0.06, 0.08, 0.11, 1)
        config_path = os.path.join(self.user_data_dir, "jarvis_config.json")
        return JarvisOmegaRoot(config_path=config_path)


if __name__ == "__main__":
    JarvisOmegaApp().run()
