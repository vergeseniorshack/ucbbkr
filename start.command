#!/bin/zsh
set -eu
cd -- "$(dirname -- "$0")"
if python3 - "${1:-}" <<'PY'
import json,urllib.request,sys
try:
 with urllib.request.urlopen('http://127.0.0.1:8766/api/health',timeout=2) as r:
  d=json.load(r)
except Exception:sys.exit(1)
if not str(d.get('version','')).startswith('vector-'):sys.exit(1)
if d.get('lan_url'):
 print('Vernier 已运行 · Wi-Fi 地址 '+d['lan_url'])
elif sys.argv[1]=='--lan':
 print('Vernier 当前仅本机运行。停止当前服务后再启动 Wi-Fi 模式。')
else:
 print('Vernier 已运行：http://127.0.0.1:8766')
PY
then
  exit 0
fi
if [ ! -f dist/index.html ] || [ -n "$(find src public index.html package.json package-lock.json vite.config.ts -newer dist/index.html -print)" ]; then
  npm ci --no-fund --no-audit
  npm run build
fi
echo '浏览器访问 http://127.0.0.1:8766；在此终端按 Ctrl-C 停止。'
exec python3 backend/server.py "$@"
