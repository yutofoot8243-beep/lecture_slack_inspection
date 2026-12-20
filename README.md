# 最終課題での取り組み（AIE2026 PJT04：違反検知の精度向上と多言語対応）

> この節は、AI エンジニアリング実践講座 2026 の最終課題として追加した。もとの README は、この節の後ろにそのまま残している。
> 詳しい分析・設計の考え方・結果は、提出した説明資料（PDF）に書いている。

## ① 取り組んだ課題と内容

| 課題 | 取り組んだこと |
|---|---|
| 準備：Bedrock への移行 | 判定を Amazon Bedrock（Amazon Nova Lite）で動くようにした（`DETECTION_MODE=bedrock`）。Decisions API は Bedrock に無いので、予備経路（経路 B）と同じ 2 段の判定を Converse API で行う。これを Bedrock 版ベースラインとした |
| 課題 1：判定の精度（必須） | 取りこぼし（見逃し）を最優先で減らし、そのうえで誤検知を減らした |
| 課題 2：言語による精度の差（必須） | 6 言語（日本語・英語・中国語・アラビア語・フランス語・スワヒリ語）ごとに測り、取りこぼしの差を縮めた |
| 課題 3：判定にかかる費用 | プロンプトキャッシュで、1 投稿あたりの費用を下げた |
| 課題 4：条文の付け方 | 正解の条文との一致を測った（改善は今後の課題） |

優先順位は、取りこぼし ＞ 判定の失敗 ＞ 誤検知 ＞ 言語の差 ＞ 費用 ＞ 判定時間とした。誤検知は運営が目で除けるが、見逃した投稿には気づけないため。

### 結果（最終評価用データ test：140 件、各 3 回判定の平均）

改善は開発用データ（dev）だけを見て行い、test は最後に測った（データの分け方は ③）。

| | Bedrock 版ベースライン | 改善版 |
|---|---|---|
| 取りこぼし（件） | 3.0 | **2.3** |
| 誤検知（件） | 9.3 | **7.0** |
| 判定の失敗（件） | 0 | 0 |
| 再現率 | 0.951 | 0.951〜0.967 |
| 適合率 | 0.853〜0.866 | 0.892〜0.894 |
| 言語ごとの取りこぼし（1 回目） | 英 1・スワヒリ 2、他 0 | 英 1・スワヒリ 1、他 0 |
| 判定時間 中央値／95 パーセンタイル | 0.75／1.27 秒 | 0.90／1.42 秒 |
| 1 投稿あたりの費用（違反の割合 5% として） | 0.000264 ドル | **0.000164 ドル（−38%）** |

- 誤検知がスワヒリ語に偏る（7 件中 5 件）など、残った課題も説明資料に書いている

### 参考：全件（354 件、各 3 回判定の平均）と OpenAI 版（発注書の値）

| | OpenAI 版（gpt-6-luna、経路 B） | Bedrock 版ベースライン | 改善版 |
|---|---|---|---|
| 取りこぼし（件） | 9 | 14.0 | **5.0** |
| 誤検知（件） | 48 | 17.7 | **14.3** |
| 再現率 | 0.941 | 0.908 | 0.961〜0.974 |
| 適合率 | 0.750 | 0.885〜0.891 | 0.909〜0.914 |
| 1 投稿あたりの費用 | 0.000475 ドル | 0.000263 ドル | **0.000164 ドル** |

- OpenAI 版の値は発注書に記載された値（1 回の判定）。Bedrock 版の費用は違反の割合 5% として本番の割合に直した値
- モデルを Nova Lite に替えただけ（ベースライン）では取りこぼしが増えたが、改善版で OpenAI 版より少なくなった

## ② 判定方式の変更点

`bedrock` モードだけを変え、既存の `luna`・`decisions`・`llm_score` の経路は変えていない。

| 変更 | 内容 | 主なファイル |
|---|---|---|
| Bedrock の 2 段の判定 | 1 段目で warn/safe と条文の候補 3 つ、warn のときだけ 2 段目で条文を 1 つ選ぶ。JSON の形は、ツールを 1 つ渡して `toolChoice` で呼ばせて得る。範囲外の値は「違反なし」にせず判定の失敗にする | `lambda/app_inspect/services/violation_detector.py` |
| 考えてから決めさせる | 1 段目の出力を「投稿者自身の行為 → 当てはまる運営の方針 → 条文の候補 → 理由 → warn/safe」の順に書かせ、結論を最後にした。結論を先に書かせると、候補の条文は正しいのに safe にする取りこぼしが多かった | `.../prompts/judge_decision_bedrock_output.txt` |
| 判断の例 | 「話題に出てくる行為」ではなく「投稿者自身の行為」で決める例を 8 つ（warn 4・safe 4）入れた。違反の報告やルールの質問への誤検知が減った。例はすべて自作で、評価用データセットの投稿は使っていない | 同上 |
| 判定の失敗への対策 | Bedrock の `ModelErrorException`（ツールの呼び出しの形が崩れる）は temperature 0 では毎回同じように起きるので、temperature を少し上げて 1 回だけ呼び直す | `violation_detector.py` |
| プロンプトキャッシュ | 投稿ごとに変わらない部分（運営の方針と全条文）の後ろにキャッシュの区切り（`cachePoint`）を置く。環境変数 `BEDROCK_PROMPT_CACHE=false` で無効にできる | `violation_detector.py` |
| インフラ | CDK のパラメータ `DetectionMode` に `bedrock` を足し、`BedrockModelId` と Bedrock を呼ぶ権限（`bedrock:InvokeModel`）を app_inspect に付けた | `infra/stacks/infra_stack.py` |

変更した判定の処理には、テストを足した（`tests/unit/test_violation_detector_bedrock.py`・`tests/unit/test_app_inspect_bedrock.py`）。

## ③ 評価の実行手順

```bash
# 自動テスト（AWS には接続しない）
pip install -r requirements.txt
pytest tests/
```

違反検知の評価は promptfoo で行う。手順の詳細は [`evals/README.md`](evals/README.md) の「Bedrock で評価する」。

```bash
cd evals/promptfoo
# 1. 配布されたデータセットを、シナリオ単位で dev と test に分けて変換する（データセットはリポジトリに置かない）
python split_dataset.py <データセットのパス>/eval_posts.jsonl   # → datasets/eval_posts_dev.jsonl・eval_posts_test.jsonl
python load_dataset.py <データセットのパス>/eval_posts.jsonl                                   # 全件 → datasets/testcases.yaml
python load_dataset.py datasets/eval_posts_dev.jsonl  --output datasets/testcases_dev.yaml
python load_dataset.py datasets/eval_posts_test.jsonl --output datasets/testcases_test.yaml

# 2. AWS の認証情報・地域・単価（USD / 100 万トークン）
export AWS_PROFILE=... BEDROCK_REGION=ap-northeast-1
export BEDROCK_PRICE_IN=... BEDROCK_PRICE_OUT=... BEDROCK_PRICE_CACHED=...

# 3. 開発用（dev）で測る。最終評価用（test）は最後に 1 回だけ
npx promptfoo eval -c promptfooconfig.bedrock.dev.yml  --filter-providers '^bedrock-nova-lite$' --repeat 3 --no-cache -o output/dev.json
npx promptfoo eval -c promptfooconfig.bedrock.test.yml --filter-providers '^bedrock-nova-lite$' --repeat 3 --no-cache -o output/test.json

# 4. 言語別の取りこぼし・誤検知・再現率・適合率・失敗・安定性・時間・費用
python summarize.py output/test.json --csv output/test_summary.csv
```

- データの分け方：同じ場面の別の言語版が dev と test の両方に入らないように、シナリオ単位で分けた（`split_dataset.py`、seed 固定）
- 結果のファイルには投稿の本文が入るので、`--share` は使わない

## ④ 追加した評価用データ

なし（発注者が提供した 354 件を、dev 214 件・test 140 件に分けて使った）。

## ⑤ 特に評価してほしいポイント

1. **取りこぼしを増やさずに、誤検知と費用を下げた**：test で取りこぼし 3.0 → 2.3、誤検知 9.3 → 7.0、費用 −38%
2. **原因を分析してから直した**：ベースラインの取りこぼしは、正しい条文を候補に挙げながら結論だけ safe にしていた。そこで「結論を最後に書かせる」ようにした。その副作用で増えた誤検知（違反の報告や質問を違反とみなす）には、判断の例で対処した
3. **効かなかった案も記録した**：2 段目で確かめ直す案や、投稿をプロンプトの最後に回してキャッシュを広げる案は、dev で効果が無かったか悪化したので採らなかった。案ごとに commit し、理由を commit メッセージに残している
4. **データに合わせすぎない工夫**：シナリオ単位の dev／test 分割、目標を測る前に決めたこと、自作の例だけを使ったこと
5. **判定の失敗を「違反なし」に混ぜない**：失敗は失敗として数え、評価でも取りこぼしと分けて示した

## 使った外部のライブラリ・サービスとライセンス

| 名前 | 用途 | ライセンス・規約 |
|---|---|---|
| Amazon Bedrock（Amazon Nova Lite） | 違反の判定 | AWS のサービス条件 |
| boto3・botocore | Bedrock の呼び出し | Apache-2.0 |
| AWS CDK（aws-cdk-lib） | インフラの定義 | Apache-2.0 |
| openai | 既存の経路（変更なし） | Apache-2.0 |
| slack_sdk | Slack との連携（変更なし） | MIT |
| requests | HTTP（変更なし） | Apache-2.0 |
| promptfoo | 評価 | MIT |
| PyYAML | 評価用データの読み書き | MIT |
| pytest・pytest-mock・jsonschema | 自動テスト | MIT |

評価用データセットは発注者が提供したもので、利用条件によりリポジトリには含めていない。

---

## ディレクトリ構成

```
lecture_slack_inspection/
├── .github/               # GitHub Actions ワークフロー
├── contracts/             # API仕様・スキーマ・テストデータ
│   ├── specs/             # Markdown仕様書
│   ├── schemas/           # JSONスキーマ
│   └── fixtures/          # テスト用JSONフィクスチャ
├── evals/                 # プロンプト評価（promptfoo）
│   └── promptfoo/         # 評価設定・テストケース
├── infra/                 # AWS CDK インフラ定義
│   ├── stacks/            # CDKスタック
│   └── tests/             # インフラテスト
├── lambda/                # Lambda アプリケーション
│   ├── app_alert/         # 警告通知（承認ボタン）
│   ├── app_batch/         # バッチ処理（定期スキャン）
│   ├── app_inspect/       # 投稿検査（Events API）
│   ├── app_oauth/         # OAuth認証
│   ├── app_remind/        # リマインダー通知
│   ├── common/            # 共通モジュール
│   └── Dockerfile         # Lambdaコンテナ定義
├── prompt_engineering/    # プロンプトエンジニアリング
├── tests/                 # テストコード
│   ├── conftest.py        # pytest設定
│   ├── unit/              # ユニットテスト
│   └── integration/       # 統合テスト
├── requirements.txt       # 共通依存
└── README.md              # 本ファイル
```

---

## Lambda アプリケーション一覧

| Lambda | 役割 | トリガー |
|--------|------|----------|
| `app_inspect` | 投稿検査・違反判定 | Slack Events API |
| `app_alert` | 警告通知（承認ボタン） | Slack Interactive |
| `app_remind` | リマインダー送信 | スケジュール |
| `app_batch` | 一括スキャン処理 | スケジュール |
| `app_oauth` | ワークスペース認証 | Slack OAuth |

---

## 詳細ディレクトリ

### `contracts/`
API仕様・スキーマ・テストデータを管理。

| ディレクトリ | 説明 |
|-------------|------|
| `specs/` | Markdown仕様書（Block Kit、Lambda入力） |
| `schemas/` | JSONスキーマ（データ検証） |
| `fixtures/` | テスト用JSONデータ |

### `evals/`
プロンプト評価・改善。

- `promptfoo/`: 評価設定とテストケース
- 評価対象: `lambda/app_inspect/services/data/prompts/`

### `infra/`
AWSインフラ（CDK）。

- `stacks/`: API Gateway、Lambda、IAM定義
- `tests/`: CDKユニットテスト

### `lambda/`
アプリケーションコード（Bot本体）。

#### `app_inspect/` - 投稿検査
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambdaエントリーポイント |
| `services/inspection_flow.py` | 検出フロー制御 |
| `services/violation_detector.py` | 違反検出 |
| `services/moderation.py` | モデレーション処理 |
| `services/violation_transition.py` | 状態遷移 |
| `components/slack_builder.py` | Slackメッセージ構築 |
| `components/slack_event_parser.py` | イベント解析 |

#### `app_alert/` - 警告通知
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambdaエントリーポイント |
| `services/actions.py` | ボタンアクション処理 |

#### `app_remind/` - リマインダー
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambdaエントリーポイント |
| `services/reminder.py` | リマインダーロジック |

#### `app_batch/` - バッチ処理
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambdaエントリーポイント |
| `services/scanner.py` | スキャンロジック |

#### `app_oauth/` - OAuth認証
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambdaエントリーポイント |

#### `common/` - 共通モジュール
| ファイル | 説明 |
|----------|------|
| `notion_client.py` | Notion APIクライアント |
| `slack_utils.py` | Slackユーティリティ |
| `template_manager.py` | テンプレート管理 |
| `secret_manager.py` | シークレット管理 |
| `observability.py` | ログ・メトリクス |
| `health.py` | ヘルスチェック |

### `tests/`
テストコード。

| ディレクトリ | 説明 |
|-------------|------|
| `conftest.py` | pytest設定・フィクスチャー |
| `unit/` | ユニットテスト |
| `integration/` | 連携テスト・契約検証 |

---

### プロンプト更新
- 本番: `lambda/app_inspect/services/data/prompts/`
- 評価: `evals/promptfoo/`

### テスト追加
- ユニット: `tests/unit/test_<app>.py`
- 統合: `tests/integration/`
- 契約: `tests/integration/test_a_to_b_flow_contract.py`

### ログ確認
- `lambda/common/observability.py`で構造化ログ
- CloudWatch Logsで参照