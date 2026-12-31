# vm-hands

AI のエージェントに、見て動かせる仮想マシンを渡す道具です。マウスとキーボード（OpenAI の
computer-use と同じ手）、仮想マシンの中の Firefox、Linux のシェルを、MCP の道具として出します。
小さな窓でエージェントが動かしている画面を見られて、いつでも「操作を奪う」で人が操作を取れ、
終わったら「返す」で戻せます。

## いちばん短い始め方（Docker と Claude Code）

一行です。画面と Firefox と MCP のサーバーが、もう箱に入っています。クローンも、組み立ても、設定も要りません。

```
claude mcp add vm-hands -- docker run -i --rm --shm-size=1g ghcr.io/su-mi-ka/vm-hands:0.1.1
```

先に `docker pull ghcr.io/su-mi-ka/vm-hands:0.1.1` を打っておいてください。最初の一回で箱を取り寄せながら
起きると、待ちきれずに「繋がらない」と言われることがあります。あとは「仮想マシンでこの頁を開いて、画面を見せて」と
頼むだけです。`--rm` で毎回まっさらな機械になるので、中で作ったファイルは終わると消えます。

## 窓で見ながら使う始め方

画面を窓で見て、自分でも操作を取りたい時は、仮想マシンを別のコンテナにします。最初の一行で組み立てます。
数分かかって、大きさは 1.4GB ほどです。

```
docker build -t vm-hands-vm https://github.com/su-mi-ka/vm-hands.git
docker run -d --name vm-hands-vm --shm-size=1g vm-hands-vm
pip install git+https://github.com/su-mi-ka/vm-hands
claude mcp add vm-hands -e VM_HANDS_TRANSPORT=docker -e VM_HANDS_TARGET=vm-hands-vm -e VM_HANDS_USER=agent -e VM_HANDS_WM=openbox -- vm-hands serve
```

窓は `vm-hands view` で開きます（同じ `VM_HANDS_*` の設定を渡します）。`vm-hands` が見つからないと
言われたら、入れた場所のフルパスで書いてください。

## しくみ

`vm_hands/agent.py` だけを仮想マシンへ写し、そこで `python3` で走らせます（標準ライブラリだけ）。
仮想マシンには Xvfb・ウィンドウマネージャー・xdotool・ImageMagick（`import`）・Firefox が要ります。
同梱の `Dockerfile` は、それを Debian slim の上に入れたものです。

## 入れ方

```
pip install git+https://github.com/su-mi-ka/vm-hands
```

## 設定

`VM_HANDS_*` の環境変数か、`VM_HANDS_CONFIG` で指した TOML ファイルで決めます。両方あれば環境変数が勝ちます。
`VM_HANDS_TRANSPORT` が無いと、道具は何を設定すればよいかを返すだけで、何も走らせません。

- `VM_HANDS_TRANSPORT`: `wsl`・`docker`・`native` のどれか（必須）
- `VM_HANDS_TARGET`: WSL のディストリビューション名か、コンテナ名（wsl と docker では必須）
- `VM_HANDS_DISPLAY`（既定 `:99`）・`VM_HANDS_SIZE`（既定 `1280x800`）・`VM_HANDS_WM`（例 `openbox`）など。全部の一覧は README.md の表にあります。

使い捨てにしてよい仮想マシンかコンテナで使ってください。エージェントは、その中のユーザーができることを全部できます。

## 使い方

```
vm-hands check           # 仮想マシンの準備ができているか
vm-hands serve           # MCP（stdio）
vm-hands serve --http 127.0.0.1:8765
vm-hands view            # 見る窓
```

## 見る窓：操作を奪う／返す

- 「操作を奪う（Take control）」を押すと、その画面の操作の錠を取ります。エージェントは手を一つ打つ前に毎回この錠を見るので、次の手の前で止まり、道具は「人が操作中（human in control）」と返します。窓の中のマウスとキーボードは仮想マシンへ届きます。
- 「返す（Give back）」か窓を閉じると錠が外れます。窓が落ちた時も、5 秒で自然に外れます。

## 安全のために

- ホストではシェルを通さず、コマンドはいつも引数の並びで渡します。
- エージェントが止めるのは、自分で起こして記録したプロセスだけです（名前では止めません）。
- 焦点がパスワードの欄にある時は、文字を打ちません。

## ライセンス

MIT（LICENSE）
