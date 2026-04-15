# 人材派遣向け 勤怠差分チェックシステム

## 🚀 起動方法

```bash
cd 人材派遣システム
chmod +x start.sh
./start.sh
```

**ブラウザで http://localhost:8000 を開く**

| ロール | メール | パスワード |
|--------|--------|-----------|
| 管理者 | admin@example.com | admin1234 |
| 現場責任者 | manager@example.com | manager1234 |
| スタッフ | staff1@example.com | staff1234 |

---

## 📐 アーキテクチャ

```
打刻 API (0.1秒以内) ──→ PunchRecord 保存 ──→ レスポンス即返却
                                ↓
                    [TaskQueue に差分計算を投入]
                                ↓
                    QueueWorker (バックグラウンド)
                    ├── 差分計算 (5分閾値)
                    ├── CSV処理
                    ├── 通知送信
                    └── 日次バックアップ (毎日2時)
```

## 📁 ディレクトリ構造

```
人材派遣システム/
├── backend/
│   ├── main.py           # FastAPI エントリポイント
│   ├── database.py       # SQLAlchemy + WAL設定
│   ├── models.py         # 全テーブル定義 (インデックス付)
│   ├── auth.py           # JWT認証 + 権限管理
│   ├── routers/
│   │   ├── punch.py          # ★打刻 (最軽量・0.1秒目標)
│   │   ├── attendance.py     # 勤怠一覧・差分対応
│   │   ├── approval.py       # 承認フロー・月末締め
│   │   ├── csv_import.py     # CSV取込・テンプレート管理
│   │   ├── export.py         # CSV出力
│   │   ├── dashboard.py      # ダッシュボード・通知
│   │   ├── users.py          # ユーザー・現場・企業管理
│   │   └── audit.py          # 監査ログ・バックアップ
│   └── workers/
│       ├── queue_worker.py   # 非同期タスクキュー
│       └── csv_processor.py  # CSV非同期処理
├── frontend/
│   └── index.html        # SPA フロントエンド
├── scripts/
│   └── seed_data.py      # 初期データ投入
├── requirements.txt
├── start.sh
└── README.md
```

## ✅ 実装要件チェックリスト

| 要件 | 実装 |
|------|------|
| 打刻: 0.1秒以内・最小保存 | ✅ PunchRecord 最小カラムのみ保存、差分計算分離 |
| 非同期処理（スパイク対策） | ✅ TaskQueue + QueueWorker でバックグラウンド処理 |
| 差分検知: 5分閾値 | ✅ `DIFF_THRESHOLD_MINUTES = 5` |
| 差分検知: 休憩時間 | ✅ break_diff タイプで検知 |
| 差分検知: 欠損チェック | ✅ missing_in / missing_out |
| 差分 UI 赤色強調 | ✅ `.diff-row` CSS、差分タグ色分け |
| 差分対応: 修正・承認・コメント | ✅ `/api/attendance/{id}/diff/{id}` |
| 承認フロー 3段階 | ✅ DRAFT→SITE_APPROVED→HQ_APPROVED→FINALIZED |
| 承認履歴 | ✅ ApprovalHistory テーブル |
| 月末締め + ロック | ✅ MonthClose + is_locked フラグ |
| 締め後修正: 管理者のみ | ✅ unlock エンドポイント + 権限チェック |
| CSV複数フォーマット対応 | ✅ 自動カラム検出 + 複数フォーマット試行 |
| CSVカラムマッピング | ✅ COLUMN_ALIASES + テンプレート保存 |
| CSVエラー行検出 | ✅ error_details JSON で保存・表示 |
| CSV非同期処理 | ✅ TaskQueue → csv_processor |
| CSVテンプレート保存 | ✅ CsvTemplate テーブル、企業ごとに管理 |
| DBインデックス | ✅ user_id・date・status に複合インデックス |
| 同時アクセス対策 | ✅ SQLite WAL + skip_locked キュー |
| 打刻ログ | ✅ AuditLog (action="punch") |
| 変更履歴 | ✅ AuditLog (全操作) |
| CSVインポート履歴 | ✅ AuditLog + CsvImportJob |
| 自動バックアップ | ✅ 毎日2時にTaskQueue投入 |
| 権限管理 3段階 | ✅ admin / site_manager / staff |
| 差分強調表示 | ✅ 赤色背景・タグ色分け |
| 通知機能 | ✅ Notification テーブル + ポーリング |
| ダッシュボード | ✅ 差分件数・未処理・打刻状況・7日推移グラフ |
| GPS対応 | ✅ 打刻時 lat/lng 記録（任意） |
| CSV給与ソフト出力 | ✅ standard / payroll フォーマット |
| マルチ現場管理 | ✅ Site テーブル + フィルタ |
| エラーメッセージ | ✅ 「〇行目の○○形式が不正です」等 |

## 🔧 本番環境への切り替え

### PostgreSQL 使用時
```bash
# requirements.txtに追加
asyncpg==0.30.0

# DATABASE_URL 環境変数を設定
export DATABASE_URL="postgresql+asyncpg://user:pass@host/dbname"
```

### 環境変数
| 変数 | デフォルト | 説明 |
|------|-----------|------|
| DATABASE_URL | sqlite+aiosqlite:///./attendance.db | DB接続先 |
| SECRET_KEY | (開発用固定値) | JWT署名キー **本番は必ず変更** |
| ACCESS_TOKEN_EXPIRE_MINUTES | 480 | トークン有効期間(分) |
