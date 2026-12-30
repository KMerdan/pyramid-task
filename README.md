# ![Pyramid Task](docs/readme/cover.svg)

**日本語** · [简体中文](README.zh-CN.md) · [English](README.en.md) · [![CI](https://github.com/KMerdan/pyramid-task/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/KMerdan/pyramid-task/actions/workflows/ci.yml) · Python 3.10+ · [Apache-2.0](LICENSE)

**Pyramid Taskは、CodexとClaude Code向けの開発支援プラグインです。** ユーザーがやりたいことから逆算してタスクを決め、実装後は一連の操作を通して結果を確かめます。別のチャットでも、どこまで確認できたかがわかります。

[仕組み](#ピラミッドの仕組み) · [インストール](#インストール) · [最初の依頼](#最初の依頼) · [システム構成](#システム構成) · [他のツールとの連携](#他のツールとの連携)

## ピラミッドの仕組み

たとえば、100人分の顧客データをCSVから取り込んでいる途中で、通信が切れたとします。もう一度同じファイルを送っても大丈夫でしょうか。

**計画は上から下へ。** 頂点にゴールを置きます。次に、ゴールを達成したときに実演できることを「成果」として書き出し、それぞれに必要なタスクを決めます。

| 層 | 問い | CSV取り込みの例 |
| --- | --- | --- |
| ゴール | ユーザーは何をしたいか | 中断しても、同じファイルで安全にやり直せる |
| 成果 | どんな動作で確かめられるか | 保存済みの顧客は重複せず、残りの顧客も全員登録される |
| タスク | 何を実装し、どう試すか | 顧客IDで保存済みの行を判別し、途中で止めて再実行するテストを書く |

**検証は下から上へ。** 個々のタスクを確認した後、変更を組み合わせた状態で、50行目の保存直後に処理を止めます。同じCSVをもう一度送って、保存されたIDを元のファイルと照合します。

> **100件あっても、1人分のデータが抜けているかもしれません。** ID `050` が2件あり、`051` がなければ失敗です。実装者とは別のレビュアーが、元の100人のIDがそれぞれ1件ずつあるかを確認します。

<a name="install"></a>
## インストール

Python 3.10以上が必要です。お使いの環境に合うコマンドを実行し、プロジェクトで新しいセッションを開いてください。

### Codex

```bash
codex plugin marketplace add KMerdan/pyramid-task --ref main
codex plugin add pyramid-task@kmerdan-skills
```

### Claude Code

```bash
claude plugin marketplace add KMerdan/pyramid-task
claude plugin install pyramid-task@kmerdan-skills
```

<a name="run-your-first-intent"></a>
## 最初の依頼

まだPyramidの計画がないプロジェクトで、次の文をチャットに貼り付けます。

```text
pyramid-task:create で、途中で止まってもやり直せるCSV取り込みを計画してください。
同じファイルを再送しても、顧客IDごとに1件だけ残ることが条件です。
最初に着手できるタスクと、中断後の再実行をどう検証するかを教えてください。
```

計画を確認したら、「着手できるタスクを1件進めて、変更点とテスト結果を記録してください」と依頼します。先に完了すべき作業があれば、Pyramidがその依存関係を示します。個々の変更がテストに合格しても、再実行で重複が起きればゴールは未達成です。

<a name="resume-work-with-prior-evidence"></a>
**別のチャットで続きを進めるとき** は、同じプロジェクトを開いてこう尋ねてください。

> pyramid-task:inspect で前回の作業を確認してください。どの操作を試しましたか。まだ確認できていないことは何ですか。

<a name="try-the-example"></a>

<details>
<summary>プラグインをインストールせずにサンプルを試す</summary>

Git、Python、POSIXシェルを使い、一時ディレクトリでサンプル計画を試せます。モデルは呼び出しません。

```sh
git clone https://github.com/KMerdan/pyramid-task.git
cd pyramid-task
demo="$(mktemp -d)"
pyr=plugins/pyramid-task/scripts/pyramid.py
python3 "$pyr" create --project "$demo" --actor demo \
  --plan plugins/pyramid-task/assets/example-plan.json >/dev/null
python3 "$pyr" inspect --project "$demo" --summary
python3 "$pyr" visualize --project "$demo" --output "$demo/report.html"
echo "$demo/report.html"
```

`ready` に表示されるのは `RESEARCH-101` の1件です。最後に表示されたHTMLファイルを開くと、ほかのタスクが何を待っているかを確認できます。

</details>

<a name="system-architecture"></a>
## システム構成

![エージェントが実装結果を集め、Python CLIが計画と状態を記録し、進捗画面を生成します。](docs/readme/architecture.svg)

エージェントは作業の進め方と検証方法を提案します。Python CLIは依存関係を確認し、計画、担当者、テスト結果、引き継ぎをプロジェクトの `.pyramid/` に記録します。次のセッションでも、どの作業がどのゴールにつながるかをたどれます。

[進捗画面の例](docs/images/pyramid-task-map.png) · [操作デモ](https://kmerdan.github.io/pyramid-task/#walkthrough) · [計画の立て方](plugins/pyramid-task/references/demonstrable-increments.md) · [検証の仕組み](plugins/pyramid-task/references/development-harness.md)

## 他のツールとの連携

計画から検証まで、Pyramid Task単体で進められます。分担や進捗の確認には、次のツールを追加できます。

![Crewは作業の分担を支援し、MonitorはTaskの記録を集計してOrcaのサイドバーに渡します。](docs/readme/together.svg)

- [Pyramid Crew for Orca](https://github.com/KMerdan/pyramid-crew-orca) は、実装とレビューを別のエージェントに割り当てます。
- [Pyramid Monitor](https://github.com/KMerdan/pyramid-monitor) は、登録したワークツリーごとに進捗を集計し、週報を作成します。
- [Pyramid Monitor for Orca](https://github.com/KMerdan/pyramid-monitor-orca) は、作業中のワークツリーの情報をMonitorから受け取り、Orcaのサイドバーに表示します。

---

[スキル一覧](plugins/pyramid-task/skills/) · [設計](docs/architecture.md) · [開発への参加](CONTRIBUTING.md) · [変更履歴](CHANGELOG.md) · [リリース](https://github.com/KMerdan/pyramid-task/releases)
