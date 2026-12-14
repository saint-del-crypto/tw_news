# 台灣輿情觀測

每天彙整國內各大媒體的新聞標題，聚焦**公共議題**熱度、各家媒體報導分布與異常訊號，並支援使用者在前端自行填入 Claude API 金鑰（BYOK）即時產生 60 秒導讀與報導切角分析。

改進自 [JhuoQing/tw_news](https://github.com/JhuoQing/tw_news)，純靜態網站（GitHub Pages）＋ GitHub Actions 排程，無後端伺服器、無外部套件相依（Python 標準函式庫即可）。

## 主要改進

1. **淨化分群特徵（不靠 AI 也能看）**
   - 移除日期、純數字（如 `12/14`、`100`）、常見時間詞（今年、明年、今起、最新）與高頻通用形容詞（最高、最大、曝光等），並拉高分群純度與凝聚度門檻，避免假議題佔據前排。
2. **區分「公共議題」與「體育／娛樂／生活」**
   - 首頁「前五大公共議題」、「異常訊號」與「媒體風格指標」自動排除球賽、演藝、氣象與消費優惠；在「議題」分頁可自由切換檢視。
   - 移除低資訊量的「今日突然竄起」訊號，並將「聳動用語」從單純驚嘆號收斂為真正的情緒化詞彙。
3. **補齊弱勢來源與低樣本保護**
   - 為中央社、公視、三立、ETtoday、新頭殼補上官方分類 RSS 與 Google News 雙軌來源。
   - 若某媒體本日抓稿量低於各家來源中位數的 1/5，自動標記「樣本偏低」，排除於立場落差訊號並在介面明確提示。
4. **前端自帶 Claude 金鑰（BYOK）與資安防護**
   - 移除後端 Actions 的 AI 腳本與新聞內文爬蟲（不需在 GitHub Secrets 放金鑰）。
   - 使用者可在頁首「🤖 AI 導讀」自由選擇是否啟用 AI，輸入自己的 Anthropic Claude API Key 直接由瀏覽器呼叫官方 API：
     - **嚴格 CSP**：`connect-src 'self' https://api.anthropic.com`，杜絕金鑰外洩到第三方網域。
     - **預設不持久化**：金鑰預設僅存在記憶體（重新整理即消失）；可選勾選 `sessionStorage`（關閉分頁即自動清除），不使用 `localStorage`，並提供一鍵清除。
     - **純文字渲染與防 Prompt Injection**：所有標題與 AI 輸出均以 `textContent` 寫入 DOM，不組 HTML 字串。

## 結構

| 路徑 | 用途 |
| --- | --- |
| `index.html`、`assets/` | 網站前端（原生 JS、無外部相依、內建 BYOK Claude 呼叫） |
| `pipeline/sources.json` | 媒體清單、RSS / Google News 設定、立場標記 |
| `pipeline/fetch.py` | 抓 RSS / Google News 標題，累積到 `data/raw/<日期>.json` |
| `pipeline/analyze.py` | 淨化分群、公共議題分類、低樣本偵測、熱度與異常訊號 → `data/daily/<日期>.json` |
| `pipeline/run.py` | 排程主入口（抓取 → 分析 → 寫索引） |
| `pipeline/make_demo.py` | 產生示範資料 |
| `.github/workflows/update.yml` | 每小時抓取、分析並部署到 `gh-pages` |

## 上線步驟

1. 確認推送至 `main`。
2. 到 GitHub Repo → **Settings → Pages → Source** 選 **Deploy from a branch**，Branch 選 **gh-pages**（第一次排程跑完後才會出現）。
3. 到 **Actions → Update data and deploy → Run workflow** 手動跑一次，即可生成真實資料並發布網站。

## 本機預覽

```bash
python3 pipeline/make_demo.py   # 產生示範資料（或直接跑 python3 pipeline/run.py 抓真實資料）
python3 -m http.server 8000     # 開啟 http://localhost:8000
```
