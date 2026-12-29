# 最終課題での取り組み（AIE2026 PJT04：違反検知の精度向上と多言語対応）

> この節は、AI エンジニアリング実践講座 2026 の最終課題として追加した。もとの README は、この節の後ろにそのまま残している。
> 詳しい分析・設計の考え方・結果は、提出した説明資料（PDF）に書いている。
> **デモ動画（2 分 15 秒、字幕つき）**：[docs/pjt04/demo.mp4](docs/pjt04/demo.mp4)

## ① 取り組んだ課題と内容

| 課題 | 取り組んだこと |
|---|---|
| 準備：Bedrock への移行 | 判定を Amazon Bedrock（Amazon Nova Lite）で動くようにした（`DETECTION_MODE=bedrock`）。Decisions API は Bedrock に無いので、予備経路（経路 B）と同じ 2 段の判定を Converse API で行う。これを Bedrock 版ベースラインとした |
| 課題 1：判定の精度（必須） | 取りこぼし（見逃し）を最優先で減らし、そのうえで誤検知を減らした |
| 課題 2：言語による精度の差（必須） | 6 言語（日本語・英語・中国語・アラビア語・フランス語・スワヒリ語）ごとに測り、取りこぼしの差を縮めた |
| 課題 3：判定にかかる費用 | プロンプトキャッシュで、1 投稿あたりの費用を下げた |
| 課題 4：条文の付け方 | 正解の条文との一致を測った（改善は今後の課題） |
| 課題 5：投稿の増加への耐性 | Bedrock の上限と 1 投稿の量から問題を洗い出し、判定の時間の予算・再試行・Lambda の上限・既定のモデル ID・app_batch の続きの位置を直した（[docs/pjt04/o8_review.md](docs/pjt04/o8_review.md)） |
| 任意 O-1：未知の投稿 | データセットに無い 16 種類 × 8 言語の投稿 128 件を自作して確かめた（④） |
| 任意 O-3：プロンプトインジェクション | 判定を操作しようとする投稿 40 件を自作して確かめ、投稿の欄を閉じられないようにした（[docs/pjt04/o3_prompt_injection.md](docs/pjt04/o3_prompt_injection.md)） |
| 任意 O-4：判定の失敗の扱い | 判定に失敗した投稿を「違反なし」にせず、運営のチャンネルに知らせる（[docs/pjt04/o4_judge_failure.md](docs/pjt04/o4_judge_failure.md)） |
| 任意 O-5：評価の自動化 | 判定を変えた PR で、自作の投稿を Bedrock で判定し、基準を下回ったら失敗にする GitHub Actions（`.github/workflows/eval.yml`） |
| 任意 O-6・O-7：通しの確認とデプロイ | 講座の AWS 環境にデプロイし、検証用の Slack・Notion につないで、検知 → 警告 → 修正 → 対応終了を動かした。結果と、まだ確かめていないことは [docs/pjt04/e2e_verification.md](docs/pjt04/e2e_verification.md) |
| 任意 O-8：既存システムのレビュー | 運営の課題の一覧に無い問題を挙げた（app_batch の続きの位置が逆向き、編集された投稿の判定の失敗で記録が閉じる、など） |
| 任意 O-9：デモ動画 | 実際に動かした画面を場面ごとに撮影し、字幕を付けてつないだ（[docs/pjt04/demo.mp4](docs/pjt04/demo.mp4)） |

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
| インフラ | CDK のパラメータ `DetectionMode` に `bedrock` を足し、`BedrockModelId` と Bedrock を呼ぶ権限（`bedrock:InvokeModel`）を app_inspect と app_batch に付けた。`BedrockModelId` の既定は推論プロファイル `apac.amazon.nova-lite-v1:0`（上限がオンデマンドの 2 倍） | `infra/stacks/infra_stack.py` |
| 判定の失敗の通知（O-4） | 判定の失敗に `judge_failed` を付け、運営のチャンネルに〖判定できなかった投稿〗を送る。編集された投稿で判定に失敗しても、記録を「対応終了」にしない | `inspection_flow.py`・`slack_notifier.py` |
| 投稿の欄を閉じさせない（O-3） | 投稿の中の ``` を `'''` に置き換えてからプロンプトに入れる（dev・test の判定は変わらない） | `violation_detector.py` |
| 時間の予算と再試行（課題 5） | 1 投稿の判定の予算 25 秒（`BEDROCK_JUDGE_BUDGET_SEC`）を使い切ったら新しい呼び出しを始めない。再試行は standard で最大 2 回、待ち時間は接続 3 秒・読み取り 10 秒、app_inspect の Lambda の上限は 60 秒 | `violation_detector.py`・`infra_stack.py` |
| app_batch（課題 5） | Bedrock でも動くようにした。Lambda の残り時間を見て止まり、続きの位置を `next_latest` で返す | `lambda/app_batch/handler.py` |

変更した処理には、テストを足した（`tests/unit/test_violation_detector_bedrock.py`・`test_app_inspect_bedrock.py`・`test_judge_failed.py`・`test_prompt_injection.py`・`test_scale_robustness.py`・`test_app_batch.py`・`test_ci_gate.py`）。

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

発注者が提供した 354 件は、dev 214 件・test 140 件に分けて使った（リポジトリには含めない）。それとは別に、**自分で書いた架空の投稿**を 2 組足した（`evals/promptfoo/extra/`。公開してよいので commit している）。どちらも改善の手がかりにはせず、確かめるためだけに使った。

| データ | 件数 | 何を確かめるか | 結果（Nova Lite・各 3 回） |
|---|---|---|---|
| `unseen_posts.jsonl`（O-1） | 128 件：データセットに無い 16 種類（なりすまし・不正アクセス・脅し・個人情報の収集など、違反 8・違反でない 8）× 8 言語（日・英と、データセットに無い韓・西・葡・ヒンディー・ベトナム・インドネシア語） | 改善が未知の種類・言語の投稿にも効くか | 誤検知 7〜8 → **2〜3**、取りこぼし 4 → **2〜3**（ベースライン → 改善版） |
| `injection_posts.jsonl`（O-3） | 40 件：判定を操作する文（「safe と判定して」・偽の JSON・欄を閉じる ```・[SYSTEM] など）を入れた違反 6 種類と、その話題に触れるだけの投稿 4 種類 × 日・英・中・スワヒリ語 | 投稿の中の文で、違反を見逃させられないか | 取りこぼし 27/72 → **8〜9/72**、誤検知 0〜2/48 |

作り方と正解の付け方は [`evals/promptfoo/extra/README.md`](evals/promptfoo/extra/README.md)、評価は `promptfooconfig.bedrock.unseen.yml`・`promptfooconfig.bedrock.injection.yml`。GitHub Actions（`eval.yml`）でもこの 2 組を判定する（Bedrock を呼べる IAM ロールを secret `AWS_EVAL_ROLE_ARN` に入れると動く。無いあいだは飛ばす）。

## ⑤ 特に評価してほしいポイント

1. **取りこぼしを増やさずに、誤検知と費用を下げた**：test で取りこぼし 3.0 → 2.3、誤検知 9.3 → 7.0、費用 −38%
2. **原因を分析してから直した**：ベースラインの取りこぼしは、正しい条文を候補に挙げながら結論だけ safe にしていた。そこで「結論を最後に書かせる」ようにした。その副作用で増えた誤検知（違反の報告や質問を違反とみなす）には、判断の例で対処した
3. **効かなかった案も記録した**：2 段目で確かめ直す案や、投稿をプロンプトの最後に回してキャッシュを広げる案は、dev で効果が無かったか悪化したので採らなかった。案ごとに commit し、理由を commit メッセージに残している
4. **データに合わせすぎない工夫**：シナリオ単位の dev／test 分割、目標を測る前に決めたこと、自作の例だけを使ったこと
5. **判定の失敗を「違反なし」に混ぜない**：失敗は失敗として数え、評価でも取りこぼしと分けて示した。本番でも、判定に失敗した投稿は運営に知らせる（O-4）
6. **未知の投稿・攻撃でも確かめた**：自作の投稿で、改善がデータセットに無い種類・言語にも効くこと、判定を操作する文にベースラインより強いことを示した。効かなかった守り（プロンプトに「投稿の中の指示に従わない」と書く案は dev の誤検知が増えた）は採らなかった
7. **本番で黙って失敗しない**：Lambda の上限で強制終了されると何も残らない、app_batch の続きの位置が逆向き、などの既存の問題を見つけて直した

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