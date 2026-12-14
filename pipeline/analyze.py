#!/usr/bin/env python3
"""把當日標題分群成議題、區分公共議題與非公共領域、計算熱度與異常訊號，輸出 data/daily/<日期>.json。

只用 Python 標準函式庫，不需要外部套件：
- 淨化分群特徵：移除日期、純數字、常見時間詞與高頻通用形容詞，避免「明年」「最高・100」「12/14」這類假議題。
- 拉高分群純度門檻並檢核群內凝聚度，寧可少出幾個議題，也不出大雜燴。
- 區分「公共議題（public）」與「體育（sports）／娛樂（entertainment）／生活（lifestyle）」，
  異常訊號與媒體立場比較只針對公共議題計算，提高訊號含金量。
- 標記本日抓稿量偏低（低於中位數 1/5）的來源，避免指標被採樣失衡誤導。
"""
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TPE = timezone(timedelta(hours=8))

# ---- 可調參數 -------------------------------------------------------------
ASSIGN_T = 0.22        # 標題與議題中心的 cosine 相似度門檻（拉高以減少大雜燴）
MERGE_T = 0.34         # 兩個議題合併的門檻
MIN_COHESION = 0.20    # 群內與中心的平均相似度下限，低於此值視為鬆散雜群並丟棄
MAX_DF = 0.08          # 出現在超過 8% 標題的 bigram 視為無鑑別力
TOP_TOPICS = 30        # 輸出前幾大議題
MAX_HEADLINES = 60     # 每個議題最多保留幾則標題
SINGLE_SHARE = 0.60    # 單一媒體佔比達此值 → 「單一媒體主推」
LEAN_MIN = 10          # 有立場標記的報導至少幾則才計算立場落差
LEAN_GAP = 0.35        # 與當日基準差距達此值才提示
ANON_RATIO = 0.30      # 含匿名消息用語的標題佔比
BURST_WINDOW_MIN = 20  # 同步出稿的時間窗（分鐘）
BURST_MIN_SOURCES = 5
MATCH_T = 0.32         # 跨日議題比對門檻
LOW_SAMPLE_RATIO = 0.2 # 抓稿數低於其他來源中位數 1/5 → 標記樣本偏低

ANON = re.compile(r"知情人士|消息人士|人士透露|人士指出|據傳|據了解|據悉|爆料|驚爆|踢爆|網傳|內幕|不具名|匿名|高層透露|私下透露|放話|傳將|傳已|傳遭|盛傳")
EXCL = re.compile(r"獨家|^獨／")
CJK = re.compile(r"[一-鿿]+")
# 僅保留含英文字母的詞（例如 G20、NBA、AI、T1、F-16），排除純數字（100、12、14、2026）
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9\-]*")
DATE_NUM = re.compile(
    r"\d{2,4}\s*[年/／.-]\s*\d{1,2}(?:\s*[月/／.-]\s*\d{1,2}\s*日?)?"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*日?"
    r"|\d{1,2}\s*[/／]\s*\d{1,2}"
    r"|\d+(?:[.,]\d+)?\s*(?:萬|億|千|百|元|塊|歲|人|家|次|天|日|月|年|點|分|秒|度|%|％|折|場|勝|敗|輛|名|件|則|項|大|個)"
    r"|\b\d+\b"
)

# 排除於分群與關鍵詞之外的常見時間詞、通用形容詞、媒體套語
NOISE_TERMS = sorted({
    # 時間詞
    "今年", "明年", "去年", "今天", "今日", "明天", "明日", "昨天", "昨日",
    "今起", "明起", "週末", "周末", "本週", "本周", "下週", "下周", "上週", "上周",
    "一週", "一周", "月底", "年底", "年初", "上半年", "下半年", "最快", "最新",
    "近日", "日前", "近期", "未來", "連續", "正式", "即將", "持續", "再度", "再次",
    "同時", "目前", "現在", "已經", "終於", "首度", "首次", "搶先看",
    # 高頻通用形容詞與量詞
    "最高", "最低", "最大", "最小", "最多", "最少", "全台", "全國", "台灣", "臺灣",
    "全球", "國際", "世界", "地方", "中央", "政府", "民眾", "大家", "許多", "不少",
    "超過", "突破", "上看", "跌破", "增加", "減少", "成長", "下降", "升級", "擴大",
    "這件事", "這1事", "這一點", "原因曝光", "真相曝光", "來了", "最後一", "最後",
    # 媒體套語與動作詞
    "快訊", "獨家", "曝光", "回應", "表示", "指出", "強調", "呼籲", "宣布", "公布",
    "公開", "發布", "登場", "開跑", "開幕", "開賣", "啟售", "啟動", "實施", "續辦",
    "注意", "提醒", "一次看", "懶人包", "不斷更新", "更新", "直播", "影片", "畫面",
    "記者", "報導", "網友", "全網", "熱議", "瘋傳", "傻眼", "崩潰", "氣炸", "怒批",
    "痛批", "痛轟", "怒轟", "開嗆", "打臉", "發聲", "表態", "喊話", "警告", "點破",
    "分析師", "專家", "坦言", "直言", "驚呼", "直呼", "透露", "證實", "澄清", "否認",
    "爭議", "問題", "事件", "消息", "新聞", "真相", "關鍵", "原因", "結果", "影響",
    "建議", "方案", "計畫", "政策", "財經", "大事", "商機", "焦點", "觀點", "專訪",
    "評論", "社論", "投書", "時事", "影音", "圖輯", "整理包", "看這", "必看",
}, key=len, reverse=True)
NOISE_RE = re.compile("|".join(re.escape(w) for w in NOISE_TERMS))
STOP = set(NOISE_TERMS) | {"財經", "社會", "政治", "生活", "娛樂", "體育", "國際", "兩岸"}
LEAN_NAME = {"green": "偏綠", "blue": "偏藍"}

# 領域分類規則：用來把體育、娛樂、生活消費與「公共議題」分開
CAT_RULES = [
    ("sports", re.compile(
        r"NBA|MLB|NHL|NFL|FIFA|UEFA|UFC|F1|WTA|ATP|BWF|CPBL|PLG|TPBL|中職|職棒|職籃|羽球|網球|桌球|高爾夫|高球|足球|英超|歐冠|西甲|義甲|德甲|日職|韓職|大聯盟|冬奧|奧運|亞運|世足|世界盃|經典賽|年終賽|季後賽|總冠軍|例行賽|熱身賽|先發|全壘打|三分球|抄截|籃板|助攻|連敗|連勝|勝差|苦吞|逆轉勝|不敵|奪冠|晉級|淘汰賽|得分王|MVP|球場|球團|教練團|洋將|轉隊|簽約金|周天成|戴資穎|大谷翔平|詹皇|柯瑞|約基奇|水晶宮|曼聯|曼城|利物浦|兵工廠|皇馬|巴薩|湖人|勇士|塞爾提克|綠軍|76人|魔術|洋基|道奇|中信兄弟|統一獅|樂天桃猿|味全龍|富邦悍將|台鋼雄鷹",
        re.I
    )),
    ("entertainment", re.compile(
        r"演唱會|開唱|搶票|寬宏|遠大|拓元|售票|加場|粉絲|應援|偶像|男團|女團|韓團|日團|歌手|天后|天王|影帝|影后|女星|男星|藝人|演員|導演|票房|電影|新片|新劇|韓劇|日劇|台劇|陸劇|影集|綜藝|實境秀|金馬獎|金鐘獎|金曲獎|奧斯卡|紅毯|緋聞|戀情|認愛|分手|離婚|婚禮|產女|產子|網紅|YouTuber|實況主|寫真|劇透|收視率|BIGBANG|BTS|BLACKPINK|TWICE|蔡依林|周杰倫|五月天|張惠妹|林俊傑|王力宏|大巨蛋.{0,6}(?:開唱|演唱|啟售)",
        re.I
    )),
    ("lifestyle", re.compile(
        r"天氣預報|一週天氣|冷氣團|東北季風|鋒面通過|變天|降雨機率|氣溫|跌破\d+度|回溫|好天氣|穿搭|美食|餐廳|小吃|夜市|手搖飲|咖啡|星巴克|超商|7-11|全家|全聯|好市多|Costco|買一送一|優惠|折扣|特價|抽獎|限量|免費入園|刮刮樂|大樂透|威力彩|今彩539|統一發票|中獎號碼|星座|運勢|生肖|風水|旅遊|景點|飯店|民宿|迪士尼|環球影城|賞櫻|賞楓|溫泉|露營|愛玩車|試駕|新車|休旅車|開箱|食譜|減肥|養生|睡眠",
        re.I
    )),
]
CAT_LABEL = {"public": "公共議題", "sports": "體育", "entertainment": "娛樂", "lifestyle": "生活"}

JUNK = re.compile(r"相關報導$|^影音$")
SUFFIX = re.compile(
    r"\s*(?:[|｜]\s*#.*|[|｜]\s*[^|｜]{0,20}(?:新聞|報導|頻道|NEWS)[^|｜]{0,24}|@\w+"
    r"|[-－–—]\s*(?:娛樂|政治|社會|生活|國際|財經|體育|地方|兩岸|要聞|即時|新聞|健康|科技|旅遊|房產|股市|運動|影劇|全球|產經|上市櫃|全球財經)\S{0,4})\s*$",
    re.I,
)


def tidy(title):
    """去掉媒體自己加的尾巴（頻道名、分類名）；回傳 None 表示這則不是新聞標題。"""
    for _ in range(3):
        new = SUFFIX.sub("", title).strip()
        if new == title:
            break
        title = new
    return None if JUNK.search(title) or len(title) < 6 else title


PREFIX = re.compile(r"^(?:[(（【\[][^)）】\]]{1,6}[)）】\]]\s*)?(?:[^\s／/》]{1,8}[／》]\s*)?(?:[\u4e00-\u9fff]{2,4}觀點[：:]\s*)?")


def clean_for_features(title):
    """抽取分群特徵前先清掉欄目前綴、日期、純數字與高頻雜訊詞，避免無關標題黏在一起。"""
    s = PREFIX.sub("", title, count=1)
    s = DATE_NUM.sub(" ", s)
    s = NOISE_RE.sub(" ", s)
    return s


SEG = re.compile(r"\s*[-－–—|｜]\s*([^-－–—|｜]{0,14})$")


def strip_boilerplate(items):
    """同一媒體當天有 3 則以上標題用同樣的結尾（「- 上市櫃」「| 全球財經」這類欄目名），就把那段結尾去掉。"""
    def tail(t):
        m = SEG.search(t)
        return m.group(1).strip() if m else None
    for _ in range(3):
        count = Counter((it["source"], tail(it["title"])) for it in items)
        changed = False
        for it in items:
            tl = tail(it["title"])
            if tl is not None and count[(it["source"], tl)] >= 3:
                new = SEG.sub("", it["title"]).strip()
                if len(new) >= 6:
                    it["title"], changed = new, True
        if not changed:
            break
    return items


def runs(title):
    """分析時先去除欄目前綴、日期數字與雜訊詞，再切出連續中文字段。"""
    return CJK.findall(clean_for_features(title))


def tokens(title):
    cleaned = clean_for_features(title)
    out = []
    for r in CJK.findall(cleaned):
        out.extend(r[i:i + 2] for i in range(len(r) - 1))
    out.extend(w.lower() for w in LATIN.findall(cleaned) if len(w) >= 2)
    return out


def ngrams(title, lo=2, hi=6):
    cleaned = clean_for_features(title)
    out = set()
    for r in CJK.findall(cleaned):
        for n in range(lo, hi + 1):
            for i in range(len(r) - n + 1):
                out.add(r[i:i + n])
    out.update(w for w in LATIN.findall(cleaned) if len(w) >= 2)
    return out


def vectorize(items):
    docs = [Counter(tokens(it["title"])) for it in items]
    n = len(docs)
    df = Counter()
    for d in docs:
        df.update(d.keys())
    vecs = []
    for d in docs:
        v = {t: (1 + math.log(c)) * math.log(n / df[t]) for t, c in d.items() if 2 <= df[t] <= max(3, MAX_DF * n)}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({t: x / norm for t, x in v.items()})
    return vecs


def cluster(vecs):
    """單趟分群：每則標題併入最相近的議題中心，否則自成一群；最後再合併相近的群。"""
    cents, norms2, members = [], [], []
    index = defaultdict(set)
    for i, v in enumerate(vecs):
        if not v:
            continue
        dots = defaultdict(float)
        for t, w in v.items():
            for c in index[t]:
                dots[c] += w * cents[c][t]
        best, best_s = -1, ASSIGN_T
        for c, d in dots.items():
            s = d / math.sqrt(norms2[c])
            if s >= best_s:
                best, best_s = c, s
        if best < 0:
            cents.append(dict(v))
            norms2.append(1.0)
            members.append([i])
            for t in v:
                index[t].add(len(cents) - 1)
        else:
            norms2[best] += 2 * dots[best] + 1.0
            cen = cents[best]
            for t, w in v.items():
                cen[t] = cen.get(t, 0.0) + w
                index[t].add(best)
            members[best].append(i)

    parent = list(range(len(cents)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a in range(len(cents)):
        if len(members[a]) < 2:
            continue
        dots = defaultdict(float)
        for t, w in cents[a].items():
            for b in index[t]:
                if b > a and len(members[b]) >= 2:
                    dots[b] += w * cents[b][t]
        for b, d in dots.items():
            if d / math.sqrt(norms2[a] * norms2[b]) >= MERGE_T:
                parent[find(b)] = find(a)
    groups = defaultdict(list)
    for c in range(len(cents)):
        groups[find(c)].extend(members[c])
    return [sorted(g) for g in groups.values()]


def is_fragment(g, titles):
    """g 的左或右幾乎總是接同一個字 → 它只是更長詞語被切斷的一段。"""
    left, right, total = Counter(), Counter(), 0
    for t in titles:
        for r in CJK.findall(PREFIX.sub("", t, count=1)):
            k = r.find(g)
            while k >= 0:
                total += 1
                left[r[k - 1] if k > 0 else ""] += 1
                right[r[k + len(g)] if k + len(g) < len(r) else ""] += 1
                k = r.find(g, k + 1)
    if not total:
        return False  # 英數詞
    for side in (left, right):
        ch, c = side.most_common(1)[0]
        if ch and c / total >= 0.8:
            return True
    return False


def keyphrases(idx, grams, gdf, n_all, titles, k=5):
    size = len(idx)
    df = Counter()
    for i in idx:
        df.update(grams[i])
    need = max(2, math.ceil(0.30 * size))
    cand = {g: c for g, c in df.items() if c >= need and g not in STOP}
    cand = {g: c for g, c in cand.items() if not is_fragment(g, titles)}
    scored = sorted(cand, key=lambda g: -cand[g] * math.log(n_all / gdf[g] + 1) * math.sqrt(len(g)))
    out = []
    for g in scored:
        if any(g in o or o in g for o in out):
            continue
        out.append(g)
        if len(out) == k:
            break
    return out, {g: cand[g] for g in out}


def centroid(idx, vecs, top=30):
    c = defaultdict(float)
    for i in idx:
        for t, w in vecs[i].items():
            c[t] += w
    norm = math.sqrt(sum(x * x for x in c.values())) or 1.0
    full = {t: x / norm for t, x in c.items()}
    return full, dict(sorted(full.items(), key=lambda kv: -kv[1])[:top])


def cos(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(w * b.get(t, 0.0) for t, w in a.items())


def parse_t(s):
    return datetime.fromisoformat(s)


def classify_topic(idx, items):
    """依議題內多數標題判斷領域：sports / entertainment / lifestyle / public。"""
    votes = Counter()
    for i in idx:
        t = items[i]["title"]
        matched = None
        for cat, pat in CAT_RULES:
            if pat.search(t):
                matched = cat
                break
        if matched:
            votes[matched] += 1
    if not votes:
        return "public"
    top_cat, top_n = votes.most_common(1)[0]
    # 至少 40% 且至少 2 則標題命中非公共領域規則才歸類為該領域
    if top_n >= 2 and top_n / len(idx) >= 0.40:
        return top_cat
    return "public"


def pick_digest(g, vecs, full, items, k=3):
    """挑 2–3 則最能代表議題、且彼此角度不同（內容不重複、盡量不同媒體）的標題，當作「新聞在講什麼」。"""
    cand = [i for i in sorted(g, key=lambda i: -cos(vecs[i], full))[:30] if len(items[i]["title"]) >= 8]
    chosen = []
    while len(chosen) < k and cand:
        def score(i):
            red = max((cos(vecs[i], vecs[j]) for j in chosen), default=0.0)
            same = sum(1 for j in chosen if items[j]["source"] == items[i]["source"])
            return cos(vecs[i], full) - 0.8 * red - 0.15 * same
        best = max(cand, key=score)
        cand.remove(best)
        chosen.append(best)
    return [{"s": items[i]["source"], "t": items[i]["title"]} for i in chosen]


def find_signals(idx, items, src_meta, base_share, lean_base, is_public, low_sample_ids):
    """只對公共議題計算異常訊號；移除資訊量過低的「今日突然竄起」。"""
    if not is_public:
        return []
    size = len(idx)
    sig = []
    by_src = Counter(items[i]["source"] for i in idx)
    top_src, top_n = by_src.most_common(1)[0]
    name = lambda s: src_meta[s]["name"]

    # 1) 單一媒體主推（排除本身樣本過低的媒體）
    share = top_n / size
    if size >= 6 and share >= SINGLE_SHARE and base_share.get(top_src, 0) <= 0.30 and top_src not in low_sample_ids:
        sig.append({"type": "single", "level": "high" if share >= 0.8 else "mid",
                    "title": f"{name(top_src)}主推",
                    "detail": f"{size} 則報導中 {top_n} 則來自{name(top_src)}（{share:.0%}），該媒體今日整體佔比只有 {base_share.get(top_src, 0):.0%}。其他媒體少有跟進。"})

    # 2) 立場落差（只計算抓稿量正常的藍綠媒體，避免因某家沒抓到而被誤判為冷處理）
    lean = Counter(
        src_meta[items[i]["source"]].get("lean", "unknown")
        for i in idx if items[i]["source"] not in low_sample_ids
    )
    g, b = lean["green"], lean["blue"]
    if g + b >= LEAN_MIN and lean_base is not None:
        gs = g / (g + b)
        for side, s, base in (("green", gs, lean_base), ("blue", 1 - gs, 1 - lean_base)):
            if s - base >= LEAN_GAP:
                other = "blue" if side == "green" else "green"
                sig.append({"type": "lean", "level": "high" if s >= 0.9 else "mid",
                            "title": f"{LEAN_NAME[side]}媒體報導明顯較多",
                            "detail": f"有立場標記的 {g + b} 則報導中，{LEAN_NAME[side]}媒體佔 {s:.0%}，今日基準為 {base:.0%}；{LEAN_NAME[other]}媒體相對冷處理。"})

    # 3) 匿名／未具名消息用語
    anon = [i for i in idx if ANON.search(items[i]["title"])]
    if len(anon) >= 3 and len(anon) / size >= ANON_RATIO:
        words = Counter(m for i in anon for m in ANON.findall(items[i]["title"]))
        sig.append({"type": "anon", "level": "mid",
                    "title": "大量未具名消息用語",
                    "detail": f"{len(anon)} 則標題（{len(anon) / size:.0%}）使用「{'」「'.join(w for w, _ in words.most_common(3))}」等用語，消息來源不明確。"})

    # 4) 獨家起頭後多家跟進
    order = sorted(idx, key=lambda i: items[i]["time"])
    first = order[0]
    if EXCL.search(items[first]["title"]) and len(by_src) >= 4:
        sig.append({"type": "exclusive", "level": "low",
                    "title": f"由{name(items[first]['source'])}獨家起頭",
                    "detail": f"最早一則為{name(items[first]['source'])}的獨家（{items[first]['time'][11:16]}），之後 {len(by_src) - 1} 家媒體跟進。"})

    # 5) 多家同步出稿
    firsts = {}
    for i in order:
        if items[i].get("est"):
            continue
        firsts.setdefault(items[i]["source"], parse_t(items[i]["time"]))
    ts = sorted(firsts.values())
    best = 0
    for a in range(len(ts)):
        n = sum(1 for t in ts[a:] if t - ts[a] <= timedelta(minutes=BURST_WINDOW_MIN))
        if n > best:
            best, best_at = n, ts[a]
    if best >= BURST_MIN_SOURCES and best >= 0.6 * len(by_src):
        sig.append({"type": "burst", "level": "low",
                    "title": f"{best} 家媒體同步出稿",
                    "detail": f"{best} 家媒體在 {best_at.strftime('%H:%M')} 起 {BURST_WINDOW_MIN} 分鐘內各自發出第一則報導，常見於記者會、新聞稿或突發事件。"})
    return sig


# 移除單純的「！/!」，聚焦真正的情緒化／聳動字眼，避免天氣提醒與活動資訊拉高誤報
SENS = re.compile(r"驚爆|怒批|痛批|痛轟|怒轟|怒嗆|開砲|痛罵|狂酸|開嗆|嗆爆|傻眼|吵翻|炸鍋|打臉|超扯|太誇張|扯爆|嚇呆|嚇壞|震撼|崩潰|暴怒|看傻|慘了|氣炸|轟動|瘋傳|全網|網炸")
HOT_N = 10          # 「熱門議題」指前幾大公共議題
FOLLOW_SOURCES = 3  # 第幾家媒體跟進才算「擴散」


def media_metrics(topic_groups, items, src_count, low_sample_ids):
    """各媒體的報導風格指標（只看標題，不靠 AI；熱門與搶先僅統計公共議題）：
    hot   跟熱門程度：自家標題有多少比例在報前 10 大公共議題
    first 搶先報：前 10 大公共議題中，有幾個是由這家最先發出標題
    sens  聳動用語：標題含情緒化／聳動字眼的比例
    anon  匿名消息：標題含「知情人士」「據傳」等不具名來源用語的比例
    另回傳前 10 大公共議題的「擴散速度」中位數：從第一則到第 3 家媒體跟進的分鐘數。"""
    public_groups = [g for g, is_pub in topic_groups if is_pub]
    target_groups = public_groups[:HOT_N] if len(public_groups) >= 3 else [g for g, _ in topic_groups[:HOT_N]]

    hot_idx, first, gaps = set(), Counter(), []
    for g in target_groups:
        hot_idx.update(g)
        order = sorted(g, key=lambda i: items[i]["time"])
        first[items[order[0]]["source"]] += 1
        seen, t0 = set(), parse_t(items[order[0]]["time"])
        for i in order:
            seen.add(items[i]["source"])
            if len(seen) >= FOLLOW_SOURCES:
                gaps.append(round((parse_t(items[i]["time"]) - t0).total_seconds() / 60))
                break
    per = defaultdict(lambda: {"hot": 0, "sens": 0, "anon": 0})
    for i, it in enumerate(items):
        m = per[it["source"]]
        m["hot"] += i in hot_idx
        m["sens"] += bool(SENS.search(it["title"]))
        m["anon"] += bool(ANON.search(it["title"]))
    out = []
    for s, c in src_count.most_common():
        m = per[s]
        out.append({
            "id": s, "count": c, "low_sample": s in low_sample_ids,
            "hot": round(m["hot"] / c, 3), "first": first.get(s, 0),
            "sens": round(m["sens"] / c, 3), "anon": round(m["anon"] / c, 3),
        })
    gaps.sort()
    follow = gaps[len(gaps) // 2] if gaps else None
    return out, follow


def load_history(date, days=6):
    out = []
    d0 = datetime.strptime(date, "%Y-%m-%d")
    for k in range(1, days + 1):
        p = DATA / "daily" / f"{(d0 - timedelta(days=k)).strftime('%Y-%m-%d')}.json"
        out.append(json.loads(p.read_text(encoding="utf-8")) if p.exists() else None)
    return out  # [昨天, 前天, ...]


def analyze(date):
    raw = json.loads((DATA / "raw" / f"{date}.json").read_text(encoding="utf-8"))
    items = []
    for it in raw["items"]:
        t = tidy(it["title"])
        if t:
            items.append({**it, "title": t})
    items = strip_boilerplate(items)
    cfg = raw.get("sources") or json.loads((ROOT / "pipeline" / "sources.json").read_text(encoding="utf-8"))["sources"]
    src_meta = {s["id"]: s for s in cfg}
    n = len(items)
    if n == 0:
        print(f"[analyze] {date}: 沒有標題，略過")
        return None

    vecs = vectorize(items)
    grams = [ngrams(it["title"]) for it in items]
    gdf = Counter()
    for g in grams:
        gdf.update(g)
    src_count = Counter(it["source"] for it in items)
    base_share = {s: c / n for s, c in src_count.items()}

    # 找出抓稿數偏低的來源（低於所有有資料來源中位數的 1/5，或少於 5 則）
    counts = [c for c in src_count.values() if c > 0]
    med_count = statistics.median(counts) if counts else 0
    low_cutoff = max(5, math.ceil(med_count * LOW_SAMPLE_RATIO))
    low_sample_ids = {s for s, c in src_count.items() if c < low_cutoff}

    lean_all = Counter(
        src_meta[it["source"]].get("lean", "unknown")
        for it in items if it["source"] not in low_sample_ids
    )
    lean_base = lean_all["green"] / (lean_all["green"] + lean_all["blue"]) if lean_all["green"] and lean_all["blue"] else None

    raw_groups = [g for g in cluster(vecs) if len(g) >= 3]
    scored = []
    for g in raw_groups:
        ns = len({items[i]["source"] for i in g})
        if ns < 2 and len(g) < 6:
            continue  # 單一媒體的小群不算議題；大群留著檢視是否為「主推」
        full, vec = centroid(g, vecs)
        cohesion = sum(cos(vecs[i], full) for i in g) / len(g)
        if cohesion < MIN_COHESION:
            continue  # 群內凝聚度不足（鬆散大雜燴），寧可略過
        kws, kw_df = keyphrases(g, grams, gdf, n, [items[i]["title"] for i in g])
        if not kws:
            continue  # 找不出任何有效關鍵詞的群通常是雜訊
        cat = classify_topic(g, items)
        scored.append((len(g) * (1 + math.log(ns)), g, full, vec, kws, kw_df, cat))

    scored.sort(key=lambda x: -x[0])
    scored = scored[:TOP_TOPICS]
    max_heat = scored[0][0] if scored else 1.0

    history = load_history(date)
    topics, all_signals, kw_total = [], [], Counter()
    topic_groups = []
    for rank, (heat, g, full, vec, kws, kw_df, cat) in enumerate(scored, 1):
        is_public = cat == "public"
        topic_groups.append((g, is_public))
        rep = max(g, key=lambda i: cos(vecs[i], full))
        by_src = Counter(items[i]["source"] for i in g)
        hours = [0] * 24
        for i in g:
            hours[int(items[i]["time"][11:13])] += 1
        share = len(g) / n

        # 跨日比對：往回逐日找同一議題
        trend, days_running, alive = [], 1, True
        for h in history:
            m = None
            if h:
                cands = [(cos(vec, t.get("_v", {})), t) for t in h["topics"]]
                cands = [c for c in cands if c[0] >= MATCH_T]
                if cands:
                    m = max(cands, key=lambda c: c[0])[1]
            trend.append({"date": h["date"] if h else None, "share": round(m["share"], 4) if m else 0})
            if m and alive:
                days_running += 1
            else:
                alive = False
        prev = trend[0]["share"] if trend else 0
        if not history or history[0] is None:
            status = "—"
        elif prev == 0:
            status = "新議題"
        elif share >= prev * 1.5:
            status = "升溫"
        elif share <= prev * 0.67:
            status = "降溫"
        else:
            status = "延燒"

        signals = find_signals(g, items, src_meta, base_share, lean_base, is_public, low_sample_ids)
        order = sorted(g, key=lambda i: items[i]["time"])
        topic = {
            "id": f"t{rank}", "rank": rank,
            "label": "・".join(kws[:2]),
            "keywords": kws, "rep": items[rep]["title"],
            "category": cat, "category_label": CAT_LABEL[cat], "is_public": is_public,
            "size": len(g), "n_sources": len(by_src),
            "heat": round(100 * heat / max_heat), "share": round(share, 4),
            "status": status, "days": days_running,
            "trend": list(reversed(trend)) + [{"date": date, "share": round(share, 4)}],
            "digest": pick_digest(g, vecs, full, items),
            "first": items[order[0]]["time"][11:16], "peak": hours.index(max(hours)),
            "by_source": dict(by_src), "hours": hours, "signals": signals,
            "headlines": [{"s": items[i]["source"], "t": items[i]["title"], "l": items[i]["link"], "h": items[i]["time"][11:16]}
                          for i in order[:MAX_HEADLINES]],
            "_v": {t: round(w, 4) for t, w in vec.items()},
        }
        topics.append(topic)
        for s in signals:
            all_signals.append({**s, "topic": topic["id"], "label": topic["label"]})
        if is_public:
            for k in kws:
                kw_total[k] += kw_df[k]

    metrics, follow = media_metrics(topic_groups, items, src_count, low_sample_ids)
    level_rank = {"high": 0, "mid": 1, "low": 2}
    all_signals.sort(key=lambda s: (level_rank[s["level"]], int(s["topic"][1:])))
    public_topics = [t for t in topics if t["is_public"]]
    in_topics = sum(t["size"] for t in topics)
    out = {
        "date": date, "updated_at": raw.get("updated_at") or datetime.now(TPE).isoformat(timespec="seconds"),
        "mode": "demo" if raw.get("demo") else "live",
        "totals": {
            "headlines": n, "sources": len(src_count),
            "topics": len(topics), "public_topics": len(public_topics),
            "top3_share": round(sum(t["size"] for t in public_topics[:3]) / n, 4),
            "in_topics_share": round(in_topics / n, 4), "follow_median": follow,
            "sensational_share": round(sum(1 for it in items if SENS.search(it["title"])) / n, 4),
            "low_sample_sources": len(low_sample_ids),
            "low_sample_cutoff": low_cutoff,
        },
        "sources": [
            {"id": s, "name": src_meta[s]["name"], "lean": src_meta[s].get("lean", "unknown"),
             "kind": src_meta[s].get("kind", ""), "count": c, "low_sample": s in low_sample_ids}
            for s, c in src_count.most_common()
        ],
        "topics": topics, "signals": all_signals,
        "keywords": [{"text": k, "n": c} for k, c in kw_total.most_common(40)],
        "media": metrics,
    }

    out_dir = DATA / "daily"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{date}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    write_index()
    print(f"[analyze] {date}: {n} 則標題 → {len(topics)} 個議題（公共 {len(public_topics)}），{len(all_signals)} 個訊號，低樣本來源 {len(low_sample_ids)} 家")
    return path


def write_index():
    days = sorted(p.stem for p in (DATA / "daily").glob("*.json"))
    (DATA / "index.json").write_text(json.dumps({"dates": days, "latest": days[-1] if days else None}), encoding="utf-8")


if __name__ == "__main__":
    date = sys.argv[1] if len(sys.argv) > 1 else datetime.now(TPE).strftime("%Y-%m-%d")
    analyze(date)
