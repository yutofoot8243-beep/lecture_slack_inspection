# 判定できなかったときの扱いと、見逃しの経路（任意要件 O-4）

最終課題（PJT04）の任意要件 O-4 の記録。LLM の呼び出しが失敗したときに見逃しにならないようにした変更と、コードから読み取った「違反の投稿が運営に届かない経路」の一覧。既存の課題の一覧（[issues.md](../requirements/issues.md) の ISS-xx）と重なるものは、その番号を書く。

## 1. 変えたこと

これまでは、判定に失敗すると結果は「違反なし」になり、Notion にも運営のチャンネルにも何も残らなかった（ISS-01）。運営が最も避けたいのは見逃しなので、「判定できなかった」を違反・違反なしとは別の結果として扱う。

| 場所 | 変更 |
|---|---|
| `violation_detector.py` | 判定の失敗（呼び出しの例外、ツールを呼ばない・enum の外の値などの答えの形の誤り）に `judge_failed=True` を付ける。理由の先頭は今までどおり `LLM判定エラー`（`JUDGE_ERROR_PREFIX`。評価の harness もこれを見る） |
| `models.py`・`moderation.py` | `ModerationResult.judge_failed` を足す。`ViolationDetector` そのものの例外（設定の誤りなど）も `judge_failed` にする。違反と判定した結果には付けない |
| `inspection_flow.py`（新しい投稿） | `judge_failed` なら、エラーのログ（`action=judge_failed`）とメトリクス `JudgeFailed` を出し、運営のチャンネルに「判定できなかった投稿」を投稿へのリンク・失敗の理由と一緒に送る。警告のボタンは付けない（違反と判定していないため）。Notion には記録しない（違反ログ DB の「結果」の選択肢を増やさずに済むように。運営は Slack の通知から投稿を確かめる） |
| `inspection_flow.py`（編集された投稿） | `judge_failed` なら、**記録の状態を変えずに**運営に知らせる。これまでは、警告済みの投稿が編集されたときに判定に失敗すると「違反ではなくなった」として対応終了にしていた（下の表の 2） |
| `app_batch/handler.py` | `judge_failed` の投稿を「違反なし」と分けて数え（戻り値の `judge_failed`・メトリクス `BatchJudgeFailed`）、投稿の `ts` をエラーのログに残す。範囲を指定してやり直せる |

知らせるのに失敗しても（Slack の API のエラーなど）、ログとメトリクスは先に出しているので、CloudWatch で気づける。メトリクス `JudgeFailed` にアラームを付けるのは、デプロイのときの作業として残す（ISS-15）。

## 2. 見逃しの経路（コードから列挙）

「違反の投稿なのに、運営に通知も記録も届かない」経路。○は今回直したもの。

| # | 経路 | どこで | 今回 | 関係する課題 |
|---|---|---|---|---|
| 1 | LLM の呼び出しの失敗・答えの形の誤りが「違反なし」になる | `violation_detector.py` の各経路の `except`、`moderation.py` | ○ 判定できなかったとして通知 | ISS-01 |
| 2 | 警告済みの投稿が編集されたとき、判定に失敗すると「違反ではなくなった」として対応終了にする | `inspection_flow.handle_edited_message` → `violation_transition.decide_edit_transition` | ○ 状態を変えずに通知 | （新規） |
| 3 | 1 投稿の処理が Lambda の上限（30 秒）を超えると、例外の処理にも入らず何も残らない。Bedrock は読み取りの待ち時間 20 秒・boto3 の既定の再試行があり、1 段目・呼び直し・2 段目が重なると 30 秒を超えうる | `_get_bedrock_client`・`infra_stack.py` の `timeout` | 課題 5 の対応で扱う | ISS-02 |
| 4 | Slack の送り直しを理由を見ずに捨てるので、1 回目の処理が途中で落ちた投稿は二度と判定されない | `app_inspect/handler.py` | 未対応 | ISS-32・ISS-03 |
| 5 | レート制限（429・ThrottlingException）にかかると、そのまま判定の失敗になる。今回の変更で通知はされるが、自動ではやり直さない | `violation_detector.py` | 通知のみ（やり直しは課題 5） | ISS-33 |
| 6 | 違反と判定しても、確信度から決めた重さが `MIN_SEVERITY_TO_ALERT` より低いと、記録も通知もしない。bedrock モードは warn の確信度を 0.8（high）にしているので当たらないが、decisions モードでは警告の確率が 0.5〜0.8 だと medium になる | `inspection_flow.handle_new_message` | 未対応（設定で避けられる） | — |
| 7 | ファイル付きの投稿など `subtype` の付いた投稿を判定しない | `slack_event_parser.py` | 未対応 | ISS-08 |
| 8 | スタッフの除外のための `users.info` が失敗すると、投稿ごと判定しない | `app_inspect/handler.py` | 未対応 | ISS-09 |
| 9 | 再警告のあと、投稿が改善されなくても期限や次の対応が無い（`再警告済み` のまま止まる） | `app_remind` | 未対応（運営の決めごと） | ISS-17 |
| 10 | `対応終了`・`対応不要` の投稿が編集で再び違反になっても、スレッドに返信するだけで状態は変わらない | `violation_transition.py` | 未対応（運営の決めごと） | ISS-17 |
| 11 | 重複の確認が失敗すると「重複なし」になる／`Message_TS` がチャンネルをまたいで一意でないため、別の投稿を重複とみなして捨てうる | `notion_client.check_duplicate_violation` | 未対応 | ISS-13 |

## 3. テスト

`tests/unit/test_judge_failed.py`（13 件）：検出器が失敗に印を付けること、`run_moderation` が印を渡すこと、新しい投稿で運営に知らせ Notion に記録しないこと、リンクが取れなくても知らせること、知らせるのに失敗しても例外を外に出さないこと、編集で違反の記録を閉じないこと、`app_batch` が失敗を分けて数えること。Slack・Notion・Bedrock は偽物で、外には接続しない。
