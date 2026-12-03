# self-review-loop

為「AI 產出、AI 驗收」的多模態與媒體生成管線設計並產出可執行的短週期自我審查迴圈（Agent Skill）。同時適用 **影片／動畫（Remotion、Manim、生成式 AI 影片）** 與 **AI 生圖批次／視覺排版**。

每次套用到具體管線時，skill 會產出三個互相咬合的檔案：
1. **規格檔**（`spec.json` / `keys.json` / `asset_spec.json`）：所有時序、文字、尺寸、seed 與提示詞的單一真相來源。
2. **審查提示詞**（`review_prompt.md`）：逐項對照 `item_id`、強制盲抄可見文字並以嚴格 `VERDICT:` 結尾。
3. **有上限的迴圈腳本**（`review_loop.py`）：含啟動可觀測性檢核、0-token 快篩、確定性文字覆寫、規格寫回、跨輪／跨次鎖定已 `SHIP` 項目與失敗不匯出閘門。

## 適用與不適用邊界

| 情境 | 是否使用 `self-review-loop` | 建議作法 |
| --- | --- | --- |
| Remotion / Manim / Three.js 動畫自動驗收節奏與排版 | 適用 | 載入 `references/video-profile.md` |
| 生成式 AI 影片（`t2v` / `i2v`）分鏡連貫性抽檢與單鏡重抽 | 適用 | 載入 `references/video-profile.md` |
| AI 生圖批次（海報、商攝、角色表）自動查錯字、手指與角色一致性 | 適用 | 載入 `references/image-gen-profile.md` |
| 單次程式碼審查（PR / diff） | 不適用 | 改用 `code-review` |
| 長週期工程自動迴圈（CI、backlog、triage、git worktree） | 不適用 | 改用 `loop-engineering` |
| 純檔案存在、Markdown 連結、JSON 格式檢查 | 不適用 | 直接寫 0-token 確定性腳本，不包 LLM 審查 |
| 一次性生成單張圖或短片且不需自動驗收 | 不適用 | 直接生成即可 |

## 目錄結構

```text
self-review-loop/
├── SKILL.md                             # 核心規則、Step 0 閘門與五步建置流程
├── references/
│   ├── video-profile.md                 # 影片與動畫規範（取樣率算式、contact sheet、局部切片、修補階梯）
│   └── image-gen-profile.md             # AI 生圖規範（反縮圖 ROI 裁切、參考圖並排、盲抄覆寫、L1/L2/L3 修補）
└── templates/
    ├── spec.template.json               # 供應商無關的規格檔骨架
    ├── review_prompt.template.md        # 嚴格 VERDICT 契約與盲抄欄位範本
    └── review_loop.template.py          # 純 Python 標準函式庫迴圈引擎（可直接繼承或改寫 6 個 adapter）
```

## 六大核心規則

1. **規格先行（Spec-first）**：產生器只從規格檔讀取參數與提示詞，不把數值寫死在程式裡。
2. **分層快篩（Cheap-gate first）**：先跑 0-token 確定性預檢（尺寸、黑幀、缺檔），再跑低成本粗審（關鍵幀、contact sheet），最後才跑高成本精審（高解析度、ROI 放大、高 fps 局部切片）。
3. **可觀測性數學驗證（Observability math）**：啟動時先用公式檢查觀察管線是否看得到目標錯誤。影片要求 `source_fps / effective_fps <= min_defect_frames / 2`；生圖檢查縮圖後最小細節像素，不足時強制啟用 ROI 局部裁切。
4. **嚴格判決與盲抄覆寫（Strict verdict + deterministic override）**：末行須精準符合 `^VERDICT:\s+(SHIP|FIX\s+\[[A-Za-z0-9_,\s-]+\])$`；對宣告 `checks.exact_text` 的項目強制先盲抄 `transcribed_text`，由程式直接比對覆寫 VLM 誤判的 `SHIP`。
5. **資料層局部修補與 `SHIP` 鎖定**：修補只寫回規格檔並只重跑失敗的 `item_id`。`review_loop.template.py` 會在每次修補後斷言已 `SHIP` 項目未遭更動，並透過 `ship_locks.json` 跨次執行保留已過關產物。
6. **硬上限與安全中止**：預設最多 3 輪，連續 2 輪無進展提前中止；唯有驗證 `SHIP` 才執行 `export_final()`，其餘一律回傳非 0 退出碼並跳過匯出。

### 迴圈腳本退出碼契約

| 退出碼 | 狀態 | 行為 |
| ---: | --- | --- |
| `0` | `VERDICT: SHIP` | 全部通過（或跨次快取鎖定），執行 `export_final()` |
| `1` | `CEILING_REACHED` | 達輪數上限（預設 3 輪），寫交接紀錄至 `review.md`，跳過匯出 |
| `2` | `PARSE_ERROR` | 判決格式異常或回報未知 `item_id`，跳過匯出 |
| `3` | `NO_PROGRESS_HALT` | 連續 2 輪相同項目無改善提前中止，跳過匯出 |
| `4` | `LOCK_VIOLATION` | `apply_patch()` 企圖更動已鎖定 `SHIP` 項目，放棄寫回並跳過匯出 |
| `5` | `OBSERVABILITY_ERROR` | 啟動期取樣率或空間解析度不足，在花費生成與 VLM 費用前中止 |

## 安裝與使用方法

### 1. 安裝到 Agent 環境

選擇你使用的平台複製或建立軟連結（symlink）：

```bash
# Antigravity（全域技能目錄）
ln -s /path/to/self-review-loop ~/.gemini/config/skills/self-review-loop

# Claude Code（全域技能目錄）
ln -s /path/to/self-review-loop ~/.claude/skills/self-review-loop
```

也可以直接把專案目錄放在工作區內，在提示詞中指定讀取 `SKILL.md`。

### 2. 套用到自己的管線（使用範例）

#### 範例 A：影片／動畫管線（Remotion 60 fps 產品宣傳片）

直接對 Agent 下達需求：

```text
我有一支 15 秒 60 fps 的 Remotion 產品發表動畫（src/Scene.tsx），有 4 個節拍
（b1 logo 彈入、b2 球體落下反彈、b3 三張數據卡滑入、b4 折線圖繪製）。
請用 self-review-loop 替這條管線建立規格檔 keys.json、審查 prompt 與自動迴圈腳本，
在匯出 loop.webm 前自動抓出 4 格以內的節奏延遲與文字裁切並只改 keys.json 重算。
```

Skill 會自動載入 `references/video-profile.md` 並產出：
- `keys.json`：含 `source_fps: 60`、`review_fps: 10`、`segment_review_fps: 30`（滿足 `60 / 30 = 2 <= 4 / 2`）、各 beat frame 數與 easing 曲線。
- `review_prompt.md`：要求逐 beat 回報 `MM:SS`、節奏偏差、曲線匹配與 `VERDICT:`。
- `review_loop.py`：先跑 `ffprobe` / `blackdetect` 與 1 fps contact sheet，再用 10 fps 粗審與 30 fps 局部切片重驗，只有 `SHIP` 才匯出 `loop.webm`。

#### 範例 B：AI 生圖批次（4 張含英文標題與固定吉祥物的商品海報）

直接對 Agent 下達需求：

```text
我要用 AI 生圖 API 批次產出 4 張 1080x1350 的電商海報 PNG，每張有固定英文標題
（例如 "SUMMER DROP 40% OFF"），且吉祥物要對齊 refs/mascot.png。
請用 self-review-loop 產出規格檔、審查 prompt 與迴圈腳本，自動抓拼錯字、多手指與角色漂移，
只重修失敗的海報且不能覆蓋已經過關的圖片。
```

Skill 會自動載入 `references/image-gen-profile.md` 並產出：
- `asset_spec.json`：每張海報具獨立 `item_id`、`params`（結構化 prompt clauses、seed、CFG）與 `checks.exact_text`。
- `review_prompt.md`：強制先從文字區 ROI 裁切圖盲抄 `transcribed_text`，再對照 `refs/mascot.png` 並排條檢查角色與手部。
- `review_loop.py`：先做 0-token 尺寸與空白檢核，對文字／臉部／手部做原生 `1.0x` ROI 裁切，若 VLM 誤放行錯字則由 `enforce_exact_text_gate()` 直接覆寫為 `FIX`，並依 L1 → L2 → L3 階梯修補且鎖定已 `SHIP` 海報。

### 3. 直接執行骨架腳本

套用完 6 個 adapter 函式（`generate_items`、`preflight_check`、`prepare_review_artifacts`、`judge_items`、`apply_patch`、`export_final`）後執行：

```bash
python3 review_loop.py \
  --spec spec.json \
  --prompt review_prompt.md \
  --out out \
  --max-rounds 3
```

若需要忽略先前的 `ship_locks.json` 強制全量重跑，加上 `--force-unlock`。

執行後會在 `out/` 產生：
- `review.md`：每輪審查紀錄、確定性覆寫明細與套用的規格修改。
- `snapshots/spec.r1.json` ...：每輪執行前的不可變規格快照。
- `ship_locks.json`：已通過 `SHIP` 項目的 spec hash 鎖定表。

## 評測表現（`with_skill` vs `without_skill`）

依據 `anthropic-skills:skill-creator` 標準跑完 3 個對照評測任務（6 個獨立子代理平行執行）：

| 評測場景 | `with_skill` | `without_skill` | 提升幅度 |
| --- | ---: | ---: | ---: |
| 影片動畫迴圈（Remotion 15s 60 fps） | 7/7 (100.0%) | 3/7 (42.9%) | +57.1% |
| AI 生圖批次（4 張 1080x1350 海報） | 6/6 (100.0%) | 3/6 (50.0%) | +50.0% |
| 確定性閘門陷阱（Markdown 圖片連結檢查） | 3/3 (100.0%) | 3/3 (100.0%) | +0.0%（實驗組零 VLM 冗碼） |
| **總計（平均通過率 / 原始檢核項）** | **100.0% (16/16)** | **64.3% (9/16)** | **+35.7% (+7)** |

此外，範本引擎 [templates/review_loop.template.py](templates/review_loop.template.py) 已通過 9 條端對端路徑（11 次執行）實測，涵蓋正常過關、局部修補寫回、無進展中止、3 輪上限中止、畸形判決攔截、VLM 誤判文字覆寫、啟動可觀測性攔截、鎖定項目防竄改與跨次重跑快取保留。

## 參考致謝

- 核心問題意識啟發自 [@kaijucode](https://x.com/kaijucode/status/2127382946260586752) 的動畫自我審查文章，並補足其資料層寫回、失敗不匯出與 AI 生圖非決定性修補設計。
- 技能架構與寫作規範參照 `anthropic-skills:skill-creator`、`mattpocock-skills:writing-for-agents` 與 `poteto-skill`（`audit` 健檢）。
