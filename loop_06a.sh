#!/bin/bash
# 06A 逐轮 build 循环：后端死了重启，build 推进 webm 缓存，直到 dist mp4 产出。用后即删。
FF="D:/code/autodemo/.venv/Lib/site-packages/ffmpeg/binaries/bin/ffmpeg.exe"
FP="D:/code/autodemo/.venv/Lib/site-packages/ffmpeg/binaries/bin/ffprobe.exe"
DIST="D:/code/autodemo/build_demo/v4-trial-06a-record-judgment/dist/v4-trial-06a-record-judgment.mp4"

for round in A B C D E F G H; do
  code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 4 http://127.0.0.1:4756/api/system/status 2>/dev/null)
  if [ "$code" != "404" ]; then
    echo "== round $round: starting backend"
    (cd /d/TradingAgentsCN4.1 && PYTHONIOENCODING=utf-8 PYTHONUTF8=1 ./vendors/python/python.exe app/__main__.py > logs/backend_loop_$round.log 2>&1 &)
    ok=0
    for i in $(seq 1 16); do
      sleep 10
      code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 4 http://127.0.0.1:4756/api/system/status 2>/dev/null)
      if [ "$code" = "404" ]; then ok=1; break; fi
    done
    if [ "$ok" != "1" ]; then echo "== round $round: backend FAILED to start"; continue; fi
  else
    echo "== round $round: backend already alive"
  fi
  sleep 2
  echo "== round $round: build start"
  cd /d/code/autodemo
  export PYTHONIOENCODING=utf-8 AUTODEMO_USER="admin" AUTODEMO_PASS="admin123" AUTODEMO_FFMPEG_BIN="$FF" AUTODEMO_FFPROBE_BIN="$FP"
  ./.venv/Scripts/autodemo.exe build demo/v4-trial-06a-record-judgment.yaml --context demo/v4-trial-06a-context.json --work build_demo/v4-trial-06a-record-judgment/work -o "$DIST" --burn > build_demo/loop_$round.log 2>&1
  if [ -f "$DIST" ]; then
    echo "== round $round: BUILD DONE, mp4 exists"
    break
  fi
  echo "== round $round: build failed, log tail:"
  tail -5 build_demo/loop_$round.log
  sleep 5
done
echo "== loop finished"
