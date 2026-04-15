#!/bin/bash
# 人材派遣 勤怠差分チェックシステム 起動スクリプト

set -e
cd "$(dirname "$0")"

echo "================================================"
echo "  人材派遣 勤怠差分チェックシステム"
echo "================================================"

# Python確認
if ! command -v python3 &>/dev/null; then
    echo "❌ Python3 が見つかりません"
    exit 1
fi

PYTHON_VERSION=$(python3 --version 2>&1 | cut -d' ' -f2 | cut -d'.' -f1,2)
echo "✅ Python $PYTHON_VERSION"

# 仮想環境
if [ ! -d ".venv" ]; then
    echo "📦 仮想環境を作成中..."
    python3 -m venv .venv
fi
source .venv/bin/activate

# パッケージインストール
echo "📦 依存パッケージをインストール中..."
pip install -q --upgrade pip
python -m pip install -r requirements.txt

# 初期データ投入（DBが存在しない場合）
if [ ! -f "attendance.db" ]; then
    echo "🗄️  初期データを投入中..."
    python3 scripts/seed_data.py
fi

# バックアップディレクトリ作成
mkdir -p backups uploads/csv

echo ""
echo "🚀 サーバー起動中..."
echo "   URL: http://localhost:8000"
echo "   API: http://localhost:8000/docs"
echo ""
echo "  終了するには Ctrl+C を押してください"
echo "================================================"

uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
