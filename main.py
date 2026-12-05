import requests
from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput


class JarvisUI(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=16, spacing=12, **kwargs)
        self.output = Label(
            text="JARVIS Ω तैयार है। नीचे सवाल लिखें और Send दबाएँ।",
            size_hint_y=0.7,
        )
        self.input_box = TextInput(
            hint_text="यहाँ लिखें...",
            multiline=False,
            size_hint_y=0.15,
        )
        self.send_btn = Button(text="Send to JARVIS", size_hint_y=0.15)
        self.send_btn.bind(on_press=self.send_query)

        self.add_widget(self.output)
        self.add_widget(self.input_box)
        self.add_widget(self.send_btn)

    def send_query(self, instance):
        msg = self.input_box.text.strip()
        if not msg:
            return
        self.input_box.text = ""
        try:
            res = requests.post(
                "http://127.0.0.1:8000/ask",
                json={"prompt": msg},
                timeout=25,
            )
            data = res.json()
            self.output.text = f"JARVIS ({data.get('source', '')}):\n\n{data.get('reply', '')}"
        except Exception as e:
            self.output.text = f"कनेक्शन एरर: {e}"


class JarvisApp(App):
    def build(self):
        return JarvisUI()


if __name__ == "__main__":
    JarvisApp().run()
