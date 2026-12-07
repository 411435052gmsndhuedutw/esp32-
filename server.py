import io
import json
import os
import platform
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import winreg
except ImportError:
    winreg = None


ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8000"))
MAX_BODY = 100_000
IS_WINDOWS = os.name == "nt" or platform.system().startswith(("Windows", "MSYS", "CYGWIN"))
runtime_api_key = None
os.environ.pop("SSLKEYLOGFILE", None)
GENERATABLE_MODEL_PREFIXES = ("gpt-3.5", "gpt-4", "gpt-5", "o1", "o3", "o4")
PROFILES = {
    "generic": "一般 ESP32 開發板，Arduino IDE ESP32 Dev Module。不可假設特定接線。",
    "shchv-28": (
        "圖片中的 SHCHV ESP32 2.8 吋觸控開發板。實際 TFT 控制器、觸控控制器與 "
        "GPIO 腳位尚未確認。若使用者沒有提供型號/腳位，請生成清楚標示待確認的 "
        "TFT_eSPI 範例，並在硬體需求中列出需要確認的資訊；不可編造腳位。"
    ),
}


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def list_ports():
    if IS_WINDOWS and winreg is not None:
        ports = []
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DEVICEMAP\SERIALCOMM",
            ) as key:
                index = 0
                while True:
                    try:
                        _, name, _ = winreg.EnumValue(key, index)
                        ports.append(name)
                        index += 1
                    except OSError:
                        break
        except OSError:
            pass
        return sorted(set(ports))

    if IS_WINDOWS:
        script = (
            "(Get-ItemProperty -Path 'HKLM:\\HARDWARE\\DEVICEMAP\\SERIALCOMM')."
            "PSObject.Properties | Where-Object Name -NotMatch '^PS' | "
            "ForEach-Object { $_.Value }"
        )
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", script],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return sorted(set(line.strip() for line in result.stdout.splitlines() if line.strip()))
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return []

    import glob

    paths = glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*") + glob.glob("/dev/cu.*")
    return sorted(set(paths))


class Handler(BaseHTTPRequestHandler):
    def send_json(self, status, data):
        body = json_bytes(data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length < 1 or length > MAX_BODY:
            raise ValueError("請求內容為空或超過大小限制。")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self):
        if self.path == "/download":
            files = ("server.py", "index.html", "README.md", "start.ps1")
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
                for name in files:
                    bundle.write(ROOT / name, arcname=name)
            content = archive.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="esp32-ai-website.zip"')
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)
            return
        if self.path == "/api/ports":
            self.send_json(200, {"ports": list_ports()})
            return
        if self.path == "/api/models":
            self.list_models()
            return
        if self.path in ("/", "/index.html"):
            content = (ROOT / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        self.send_json(404, {"error": "找不到頁面。"})

    def do_POST(self):
        try:
            data = self.read_json()
            if self.path == "/api/key":
                self.set_api_key(data)
            elif self.path == "/api/models":
                self.list_models()
            elif self.path == "/api/generate":
                self.generate(data)
            elif self.path == "/api/flash":
                self.flash(data)
            else:
                self.send_json(404, {"error": "找不到 API。"})
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.send_json(400, {"error": str(exc)})

    def set_api_key(self, data):
        global runtime_api_key
        api_key = data.get("apiKey", "")
        if not isinstance(api_key, str):
            self.send_json(400, {"error": "API Key 格式無效。"})
            return
        api_key = api_key.strip()
        if not api_key:
            runtime_api_key = None
            self.send_json(200, {"message": "已清除本機記憶體中的 API Key。"})
            return
        if not api_key.startswith("sk-") or len(api_key) > 300:
            self.send_json(400, {"error": "請輸入有效格式的 OpenAI API Key（通常以 sk- 開頭）。"})
            return
        runtime_api_key = api_key
        self.send_json(200, {"message": "API Key 已暫存在本機服務記憶體，停止服務後即清除。"})

    def list_models(self):
        api_key = runtime_api_key or os.environ.get("OPENAI_API_KEY")
        if not api_key:
            self.send_json(400, {"error": "請先輸入 API Key，才能載入此 Key 可用的模型。"})
            return
        request = urllib.request.Request(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {api_key}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                result = json.loads(response.read().decode("utf-8"))
            models = sorted(
                item["id"]
                for item in result.get("data", [])
                if isinstance(item.get("id"), str)
                and item["id"].startswith(GENERATABLE_MODEL_PREFIXES)
                and not any(
                    token in item["id"]
                    for token in ("-audio", "-realtime", "-transcribe", "-tts", "-search")
                )
            )
            self.send_json(200, {"models": models})
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            self.send_json(exc.code, {"error": f"載入可用模型失敗：{detail[:2000]}"})
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            self.send_json(502, {"error": f"無法連線載入模型清單：{exc}"})

    def generate(self, data):
        api_key = runtime_api_key or os.environ.get("OPENAI_API_KEY")
        if not api_key:
            self.send_json(400, {"error": "請先在網頁輸入 OpenAI API Key。"})
            return
        prompt = str(data.get("prompt", "")).strip()
        profile = data.get("profile")
        details = str(data.get("details", "")).strip()
        model = str(data.get("model", "gpt-4o-mini")).strip()
        reasoning_effort = data.get("reasoningEffort", "medium")
        if not prompt or len(prompt) > 5000:
            self.send_json(400, {"error": "請輸入 1 到 5000 字的功能描述。"})
            return
        if profile not in PROFILES:
            self.send_json(400, {"error": "請選擇有效的 ESP32 板型。"})
            return
        if (
            len(model) > 100
            or not re.fullmatch(r"[A-Za-z0-9._-]+", model)
            or not model.startswith(GENERATABLE_MODEL_PREFIXES)
        ):
            self.send_json(400, {"error": "請從 API Key 可用的模型清單中選擇模型。"})
            return
        reasoning_model = model.startswith(("o1", "o3", "o4", "gpt-5"))
        if reasoning_model and reasoning_effort not in ("low", "medium", "high"):
            self.send_json(400, {"error": "請選擇有效的思考程度。"})
            return

        payload = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是 Arduino ESP32 韌體工程師。依照使用者需求產生可讀、精簡的"
                        " Arduino C++ 單一 .ino 程式。只回傳 JSON，格式為 "
                        '{"code":"完整程式碼","notes":"繁體中文硬體需求、接線或限制"}。'
                        "程式只能操作本機 ESP32，不做網路掃描、憑證竊取、破壞或未授權"
                        "控制。不得虛構未知的 GPIO 或硬體型號；若資料不足，清楚標示。"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"板型：{PROFILES[profile]}\n"
                        f"補充硬體資訊：{details or '未提供'}\n"
                        f"需求：{prompt}"
                    ),
                },
            ],
        }
        if reasoning_model:
            payload["reasoning_effort"] = reasoning_effort
        else:
            payload["temperature"] = 0.2
        request = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=json_bytes(payload),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                result = json.loads(response.read().decode("utf-8"))
            message = result["choices"][0]["message"]["content"]
            output = json.loads(message)
            code = output.get("code", "")
            if not isinstance(code, str) or not code.strip() or len(code) > 50_000:
                raise ValueError("模型沒有回傳有效的 Arduino 程式碼。")
            self.send_json(
                200,
                {
                    "code": code,
                    "notes": str(output.get("notes", "")),
                    "profile": profile,
                },
            )
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            self.send_json(exc.code, {"error": f"OpenAI API 回應錯誤：{detail[:2000]}"})
        except (urllib.error.URLError, TimeoutError) as exc:
            self.send_json(502, {"error": f"連線 OpenAI API 失敗：{exc}"})
        except (KeyError, IndexError, json.JSONDecodeError, ValueError) as exc:
            self.send_json(502, {"error": f"無法解析模型回應：{exc}"})

    def flash(self, data):
        code = data.get("code", "")
        profile = data.get("profile")
        port = str(data.get("port", "")).strip()
        fqbn = str(data.get("fqbn", "")).strip()
        if not isinstance(code, str) or not code.strip() or len(code) > 50_000:
            self.send_json(400, {"error": "沒有有效程式碼可以燒錄。"})
            return
        if profile not in PROFILES or not port or not fqbn:
            self.send_json(400, {"error": "請確認板型、序列埠與 FQBN。"})
            return
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,120}", port):
            self.send_json(400, {"error": "序列埠名稱格式無效。"})
            return
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", fqbn):
            self.send_json(400, {"error": "FQBN 格式無效。"})
            return

        try:
            with tempfile.TemporaryDirectory(prefix="esp32-ai-") as temp_dir:
                sketch = Path(temp_dir) / "GeneratedSketch"
                sketch.mkdir()
                (sketch / "GeneratedSketch.ino").write_text(code, encoding="utf-8")
                compile_result = subprocess.run(
                    ["arduino-cli", "compile", "--fqbn", fqbn, str(sketch)],
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                if compile_result.returncode:
                    self.send_json(
                        400,
                        {"error": "編譯失敗：\n" + (compile_result.stderr or compile_result.stdout)[-5000:]},
                    )
                    return
                upload_result = subprocess.run(
                    ["arduino-cli", "upload", "-p", port, "--fqbn", fqbn, str(sketch)],
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                if upload_result.returncode:
                    self.send_json(
                        400,
                        {"error": "燒錄失敗：\n" + (upload_result.stderr or upload_result.stdout)[-5000:]},
                    )
                    return
            self.send_json(200, {"message": "編譯與燒錄完成。"})
        except FileNotFoundError:
            self.send_json(501, {"error": "找不到 arduino-cli。請先安裝 Arduino CLI 並設定 ESP32 板卡核心。"})
        except subprocess.TimeoutExpired:
            self.send_json(504, {"error": "編譯或燒錄逾時，請檢查板子連線後再試。"})

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args))


if __name__ == "__main__":
    print(f"ESP32 自然語言燒錄助手：http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
