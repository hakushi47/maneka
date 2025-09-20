import sqlite3
import datetime
from config import DATABASE_NAME

def get_db_connection():
    """データベース接続を取得します。"""
    conn = sqlite3.connect(DATABASE_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """データベースのテーブルを初期化します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # walletsテーブル
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS wallets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        balance INTEGER NOT NULL
    )
    """)
    
    # transactionsテーブル
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        wallet_id INTEGER NOT NULL,
        type TEXT NOT NULL, -- 'income' or 'expense'
        category TEXT NOT NULL,
        amount INTEGER NOT NULL,
        timestamp DATETIME NOT NULL,
        message_id INTEGER,
        FOREIGN KEY (wallet_id) REFERENCES wallets (id)
    )
    """)
    
    conn.commit()
    conn.close()

def find_wallet_by_name(name):
    """名前で財布を検索します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM wallets WHERE ? LIKE name || '%_財布' OR ? LIKE name || '%' ORDER BY length(name) DESC LIMIT 1", (name, name,))
    wallet = cursor.fetchone()
    conn.close()
    return wallet

def create_wallet(name, balance):
    """新しい財布を作成します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("INSERT INTO wallets (name, balance) VALUES (?, ?)", (name, balance))
        conn.commit()
        wallet_id = cursor.lastrowid
        conn.close()
        return get_wallet(wallet_id)
    except sqlite3.IntegrityError:
        conn.close()
        return None

def get_wallet(wallet_id):
    """IDで財布を取得します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM wallets WHERE id = ?", (wallet_id,))
    wallet = cursor.fetchone()
    conn.close()
    return wallet

def get_all_wallets():
    """すべての財布の情報を取得します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM wallets ORDER BY name ASC")
    wallets = cursor.fetchall()
    conn.close()
    return wallets

def update_wallet_balance(wallet_id, new_balance):
    """財布の残高を更新します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE wallets SET balance = ? WHERE id = ?", (new_balance, wallet_id))
    conn.commit()
    conn.close()

def add_transaction(wallet_id, type, category, amount, message_id):
    """取引を記録します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    timestamp = datetime.datetime.now()
    cursor.execute(
        "INSERT INTO transactions (wallet_id, type, category, amount, timestamp, message_id) VALUES (?, ?, ?, ?, ?, ?)",
        (wallet_id, type, category, amount, timestamp, message_id)
    )
    conn.commit()
    conn.close()

def find_transactions_on_date(wallet_id, category, amount, target_date):
    """指定された条件で取引を検索します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    query = """
    SELECT * FROM transactions 
    WHERE wallet_id = ? AND category = ? AND amount = ? AND date(timestamp) = ?
    ORDER BY timestamp DESC
    """
    cursor.execute(query, (wallet_id, category, amount, target_date))
    transactions = cursor.fetchall()
    conn.close()
    return transactions

def delete_transaction(transaction_id):
    """取引を削除し、財布の残高を更新します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 削除前に取引情報を取得
    cursor.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,))
    transaction = cursor.fetchone()
    if not transaction:
        conn.close()
        return None

    # 取引を削除
    cursor.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))
    
    # 財布の残高を更新
    wallet = get_wallet(transaction['wallet_id'])
    if transaction['type'] == 'income':
        new_balance = wallet['balance'] - transaction['amount']
    else: # expense
        new_balance = wallet['balance'] + transaction['amount']
    
    cursor.execute("UPDATE wallets SET balance = ? WHERE id = ?", (new_balance, wallet['id']))
    
    conn.commit()
    conn.close()
    return get_wallet(wallet['id']) # 更新後の財布情報を返す

def delete_wallet(wallet_id):
    """財布と関連する取引をすべて削除します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 関連する取引を削除
    cursor.execute("DELETE FROM transactions WHERE wallet_id = ?", (wallet_id,))
    
    # 財布を削除
    cursor.execute("DELETE FROM wallets WHERE id = ?", (wallet_id,))
    
    conn.commit()
    conn.close()
    return True

def create_transfer_transaction(from_wallet_id, to_wallet_id, amount, message_id):
    """財布間の振替処理を行います。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    timestamp = datetime.datetime.now()
    
    try:
        # 送金元の残高を減らす
        cursor.execute("UPDATE wallets SET balance = balance - ? WHERE id = ?", (amount, from_wallet_id))
        # 送金元の支出取引を記録
        cursor.execute(
            "INSERT INTO transactions (wallet_id, type, category, amount, timestamp, message_id) VALUES (?, ?, ?, ?, ?, ?)",
            (from_wallet_id, 'expense', '振替', amount, timestamp, message_id)
        )
        
        # 送金先の残高を増やす
        cursor.execute("UPDATE wallets SET balance = balance + ? WHERE id = ?", (amount, to_wallet_id))
        # 送金先の収入取引を記録
        cursor.execute(
            "INSERT INTO transactions (wallet_id, type, category, amount, timestamp, message_id) VALUES (?, ?, ?, ?, ?, ?)",
            (to_wallet_id, 'income', '振替', amount, timestamp, message_id)
        )
        
        conn.commit()
    except sqlite3.Error as e:
        conn.rollback()
        print(f"振替処理中にエラーが発生しました: {e}")
        return None, None
    finally:
        conn.close()
        
    return get_wallet(from_wallet_id), get_wallet(to_wallet_id)

def find_transactions_by_message_id(message_id):
    """メッセージIDで取引を検索します。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM transactions WHERE message_id = ?", (message_id,))
    transactions = cursor.fetchall()
    conn.close()
    return transactions