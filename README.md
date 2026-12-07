# ESP32 自然語言燒錄助手

在本機瀏覽器描述功能，由 OpenAI 產生 Arduino 程式碼，再透過 Arduino CLI 編譯並燒錄至已連接的 ESP32。

## 啟動

1. 安裝 Python 3.10+、[Arduino CLI](https://arduino.github.io/arduino-cli/latest/installation/)；安裝 ESP32 板卡核心：

   ```powershell
   arduino-cli core update-index
   arduino-cli core install esp32:esp32
   ```

2. 在 PowerShell 進入此資料夾並啟動本機服務：

   ```powershell
   python .\server.py
   ```

3. 開啟 http://127.0.0.1:8000，在網頁輸入新的 API Key 並按「暫存 Key」。網站會向 OpenAI 查詢此 Key 可用的文字生成模型，再讓你選模型；推理模型可調整低、中、高思考程度。Key 僅暫存在本機 Python 服務記憶體，不會儲存到磁碟或瀏覽器；停止服務後即清除。請勿使用曾貼到聊天中的 Key。停止服務請回到 PowerShell 按 Ctrl+C。

按「生成並直接燒錄」後，網站會生成韌體、編譯並上傳至所選序列埠；需先確認連接埠確實是 ESP32。燒錄需要安裝 Arduino CLI 與 ESP32 板卡核心。

## 板型提醒

- **一般 ESP32**：使用 `esp32:esp32:esp32`（ESP32 Dev Module）作為預設 FQBN；請依實際板子調整。
- **SHCHV 2.8 吋螢幕板**：圖片無法確認螢幕/觸控控制器與 GPIO 腳位。請先查看板子型號或原廠腳位表，將控制器和接線填在「硬體補充」；不要直接燒錄使用猜測腳位的程式。

API Key 僅由本機 Python 後端讀取。請勿把此服務暴露到公網；燒錄前先檢查產生的程式碼與接線。`start.ps1` 仍可用於以隱藏終端提示方式設定 Key。
