# Codex 用の作業指針

作業前にリポジトリ直下の [CLAUDE.md](CLAUDE.md) を読み、共通の開発ルールとして適用する。
環境構築・テストは「Commands」、判定の仕組みは「Architecture」、既知の課題は
「Known issues」、このフォークの運用は「Fork-specific rules」を参照する。
文書と実装が食い違う場合は、実装を確認する。

- 改善方針を決める前に `docs/final_project/development_policy.md` を読む。誤検知を減らすために見逃しを増やさない。
- 判定を変えたら対応するテストを追加し、ルートで `uv run --locked pytest tests/ -q` を実行する。
- 評価データ、評価結果、実際の投稿、認証情報、`.env*` はコミットしない。評価で `--share` を使わない。
- push 先は `origin` のみ。`upstream` への push とプルリクエスト作成は禁止。
- 評価データなどの原本と保存済みのベースラインを上書きしない。対象と出力先の決まりは、CLAUDE.md の「Fork-specific rules」に従う。
