import discord
from discord.ext import tasks
import re
import config
import database
import datetime

# discord.py v2.0+ から必要
intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)

# 財布登録を待っているユーザーの状態を保存
# {(user_id, channel_id): transaction_details}
pending_wallet_creations = {}

def parse_message(message_content):
    """メッセージを解析して操作内容を抽出する"""
    
    # 1. 財布一覧表示コマンド
    match = re.search(r'財布の中身(を)?見せて', message_content)
    if match:
        return {'type': 'show_wallets'}

    # 2. 削除コマンド
    match = re.search(r'(.+?)(?:の財布)?を削除(?:して)?', message_content)
    if match:
        tx_match = re.search(r'(一昨日|昨日|今日)?(?:、)?(.+?)(?:の財布)?の(.+?)(\d+)円を削除(?:して)?', message_content)
        if tx_match:
            return {
                'type': 'delete_transaction',
                'relative_date': tx_match.group(1),
                'wallet_name': tx_match.group(2).strip(),
                'category': tx_match.group(3).strip(),
                'amount': int(tx_match.group(4))
            }
        return {'type': 'delete_wallet', 'wallet_name': match.group(1).strip()}

    # 3. 財布登録/残高修正コマンド
    match = re.search(r'(.+?)(?:の財布)?を(\d+)円で登録(?:して)?', message_content)
    if match:
        return {'type': 'register', 'wallet_name': match.group(1).strip(), 'amount': int(match.group(2))}

    match = re.search(r'(.+?)(?:の財布)?の残高を(\d+)円に変更(?:して)?', message_content)
    if match:
        return {'type': 'update_balance', 'wallet_name': match.group(1).strip(), 'amount': int(match.group(2))}

    # 4. 取引記録コマンド
    match = re.search(r'(.+?)から(.+?)へ(\d+)円(?:振替|移動)', message_content)
    if match:
        return {
            'type': 'transfer',
            'from_wallet_name': match.group(1).strip(),
            'to_wallet_name': match.group(2).strip(),
            'amount': int(match.group(3))
        }

    match = re.search(r'(?:(.+?)(?:の財布)?で)?(.*?)(\d+)円(.*)', message_content)
    if match:
        wallet_name = match.group(1).strip() if match.group(1) else 'デフォルト'
        text = match.group(2) + match.group(4)
        amount = int(match.group(3))
        
        income_keywords = ['給与', '収入', 'もらった', '稼いだ']
        transaction_type = 'income' if any(kw in text for kw in income_keywords) else 'expense'
        
        category = "その他"
        if transaction_type == 'income':
            category = "給与"
        else:
            expense_categories = ['食費', '交通費', '趣味', '交際費', '雑費']
            for cat in expense_categories:
                if cat in text:
                    category = cat
                    break
        
        return {
            'type': 'transaction',
            'wallet_name': wallet_name,
            'transaction_type': transaction_type,
            'category': category,
            'amount': amount
        }

    return None

# 日本時間(JST)を定義
JST = datetime.timezone(datetime.timedelta(hours=9))

@tasks.loop(time=datetime.time(hour=2, minute=0, tzinfo=JST))
async def batch_record_task():
    """夜間にメッセージをまとめて記録するタスク"""
    print(f"[{datetime.datetime.now(JST)}] 夜間バッチ処理を開始します。")
    channel = client.get_channel(config.BATCH_CHANNEL_ID)
    if not channel:
        print(f"エラー: チャンネルID {config.BATCH_CHANNEL_ID} が見つかりません。")
        return

    processed_count = 0
    skipped_count = 0
    failed_count = 0

    # 過去24時間のメッセージを取得
    history_after = datetime.datetime.now(JST) - datetime.timedelta(days=1)
    messages = [m async for m in channel.history(after=history_after, limit=None)]
    messages.reverse() # 古い順に処理する

    for message in messages:
        # ボット自身のメッセージは無視
        if message.author == client.user:
            continue

        # 処理済みか確認
        if len(database.find_transactions_by_message_id(message.id)) > 0:
            skipped_count += 1
            continue

        # メッセージ内容をクリーニング
        cleaned_content = None
        if message.content.startswith(client.user.mention):
            cleaned_content = message.content.replace(client.user.mention, "").strip()
        elif message.content.startswith(f'@{client.user.name}'):
            cleaned_content = message.content.replace(f'@{client.user.name}', "", 1).strip()
        
        if not cleaned_content:
            continue

        parsed_data = parse_message(cleaned_content)
        if not parsed_data:
            continue

        command_type = parsed_data.get('type')

        # 取引記録または振替のみを対象
        if command_type == 'transaction':
            wallet = database.find_wallet_by_name(parsed_data['wallet_name'])
            if wallet:
                amount = parsed_data['amount']
                trans_type = parsed_data['transaction_type']
                new_balance = wallet['balance'] + amount if trans_type == 'income' else wallet['balance'] - amount
                database.add_transaction(wallet['id'], trans_type, parsed_data['category'], amount, message.id)
                database.update_wallet_balance(wallet['id'], new_balance)
                processed_count += 1
            else:
                failed_count += 1
        
        elif command_type == 'transfer':
            from_wallet = database.find_wallet_by_name(parsed_data['from_wallet_name'])
            to_wallet = database.find_wallet_by_name(parsed_data['to_wallet_name'])
            amount = parsed_data['amount']

            if from_wallet and to_wallet and from_wallet['id'] != to_wallet['id'] and from_wallet['balance'] >= amount:
                database.create_transfer_transaction(from_wallet['id'], to_wallet['id'], amount, message.id)
                processed_count += 1
            else:
                failed_count += 1

    print(f"[{datetime.datetime.now(JST)}] 夜間バッチ処理が完了しました。")
    
    # 結果を報告
    embed = discord.Embed(title="🌙 夜間バッチ処理 結果報告", color=discord.Color.purple())
    embed.add_field(name="処理期間", value=f"{history_after.strftime('%Y-%m-%d %H:%M')}以降", inline=False)
    embed.add_field(name="✅ 記録した取引件数", value=processed_count, inline=True)
    embed.add_field(name="⏭️ スキップした件数", value=skipped_count, inline=True)
    embed.add_field(name="❌ 失敗した件数", value=failed_count, inline=True)
    await channel.send(embed=embed)

@client.event
async def on_ready():
    print(f'{client.user} としてログインしたよ')
    database.init_db()
    print('データベースの準備OK！')
    batch_record_task.start()

@client.event
async def on_message(message):
    if message.author == client.user:
        return

    cleaned_content = None
    if message.content.startswith(client.user.mention):
        cleaned_content = message.content.replace(client.user.mention, "").strip()
    elif message.content.startswith(f'@{client.user.name}'):
        cleaned_content = message.content.replace(f'@{client.user.name}', "", 1).strip()

    if cleaned_content is None:
        return

    user_key = (message.author.id, message.channel.id)

    if user_key in pending_wallet_creations:
        try:
            balance = int(re.search(r'(\d+)', cleaned_content).group(1))
            details = pending_wallet_creations[user_key]
            wallet_name = details['wallet_name']
            wallet = database.create_wallet(wallet_name, balance)
            if not wallet:
                await message.channel.send(f"❗ 財布「{wallet_name}」はもうあるみたいだよ。")
                del pending_wallet_creations[user_key]
                return
            await message.channel.send(f"✅ 財布「{wallet_name}」を残高{balance:,}円で作ったよ！")
            await process_transaction(message, details, wallet)
            del pending_wallet_creations[user_key]
        except (ValueError, AttributeError):
            await message.channel.send(f"❗ 金額がわからなかったな。もう一回、最初の残高を数字で教えて！ (例: `@{client.user.name} 10000`) ")
        return

    parsed_data = parse_message(cleaned_content)
    if not parsed_data:
        await message.channel.send(f"❓ んー、コマンドがわからなかったよ。\n例: `@{client.user.name} 財布Aで食費500円`")
        return

    command_type = parsed_data.get('type')
    
    if command_type == 'show_wallets':
        wallets = database.get_all_wallets()
        if not wallets:
            await message.channel.send("👛 まだ財布が登録されてないみたいだよ。")
            return
        embed = discord.Embed(title="👛 財布一覧", color=discord.Color.blue())
        total_balance = 0
        for wallet in wallets:
            embed.add_field(name=wallet['name'], value=f"{int(wallet['balance']):,}円", inline=False)
            total_balance += wallet['balance']
        embed.set_footer(text=f"合計残高: {int(total_balance):,}円")
        await message.channel.send(embed=embed)
        return

    wallet_name = parsed_data.get('wallet_name')
    wallet = None
    wallet_commands = ['update_balance', 'transaction', 'delete_wallet', 'delete_transaction']
    if command_type in wallet_commands:
        wallet = database.find_wallet_by_name(wallet_name)
        if not wallet and command_type != 'transaction':
            await message.channel.send(f"❗ 財布「{wallet_name}」が見つからないよ。")
            return
    
    if command_type == 'register':
        existing_wallet = database.find_wallet_by_name(wallet_name)
        if existing_wallet:
            await message.channel.send(f"❗ 財布「{wallet_name}」はもうあるよ。")
        else:
            new_wallet = database.create_wallet(wallet_name, parsed_data['amount'])
            await message.channel.send(f"✅ 財布「{new_wallet['name']}」を登録したよ！\n残高: {new_wallet['balance']:,}円")
        return
    elif command_type == 'update_balance':
        database.update_wallet_balance(wallet['id'], parsed_data['amount'])
        await message.channel.send(f"✅ 残高を更新したよ！\n財布: {wallet['name']}\n新しい残高: {parsed_data['amount']:,}円")
        return
    elif command_type == 'transaction':
        if not wallet:
            pending_wallet_creations[user_key] = parsed_data
            await message.channel.send(f"❓ 財布「{wallet_name}」が見つからないな…\n新しく作るから、最初の残高を教えて！ (例: `@{client.user.name} 10000円`) ")
        else:
            await process_transaction(message, parsed_data, wallet)
        return
    elif command_type == 'delete_wallet':
        database.delete_wallet(wallet['id'])
        await message.channel.send(f"✅ 財布「{wallet['name']}」と関連データをぜんぶ削除したよ。")
        return
    elif command_type == 'delete_transaction':
        today = datetime.date.today()
        rel_date = parsed_data.get('relative_date')
        if rel_date == '一昨日':
            target_date = today - datetime.timedelta(days=2)
        elif rel_date == '昨日':
            target_date = today - datetime.timedelta(days=1)
        else:
            target_date = today
        transactions = database.find_transactions_on_date(wallet['id'], parsed_data['category'], parsed_data['amount'], target_date)
        if len(transactions) == 0:
            await message.channel.send("❗ その取引、見つからなかったよ。")
        elif len(transactions) > 1:
            await message.channel.send("❗ 同じ取引がいくつか見つかったから、どれを消せばいいか分からなかった…処理をやめとくね。")
        else:
            transaction_to_delete = transactions[0]
            updated_wallet = database.delete_transaction(transaction_to_delete['id'])
            embed = discord.Embed(title="✅ 取引を削除したよ！", color=0xFF4C4C)
            embed.add_field(name="財布", value=updated_wallet['name'], inline=False)
            embed.add_field(name="削除したやつ", value=f"{transaction_to_delete['category']} ({transaction_to_delete['amount']:,}円)", inline=False)
            embed.add_field(name="今の残高", value=f"{updated_wallet['balance']:,}円", inline=False)
            await message.channel.send(embed=embed)
        return

    elif command_type == 'transfer':
        from_wallet_name = parsed_data['from_wallet_name']
        to_wallet_name = parsed_data['to_wallet_name']
        amount = parsed_data['amount']

        from_wallet = database.find_wallet_by_name(from_wallet_name)
        to_wallet = database.find_wallet_by_name(to_wallet_name)

        if not from_wallet:
            await message.channel.send(f"❗ 送金元の財布「{from_wallet_name}」が見つからないよ。")
            return
        if not to_wallet:
            await message.channel.send(f"❗ 送金先の財布「{to_wallet_name}」が見つからないよ。")
            return
        if from_wallet['id'] == to_wallet['id']:
            await message.channel.send(f"❗ 同じ財布の間では振替できないよ。")
            return
        if from_wallet['balance'] < amount:
            await message.channel.send(f"❗ 財布「{from_wallet['name']}」の残高が足りないよ！（残高: {from_wallet['balance']:,}円）")
            return

        updated_from_wallet, updated_to_wallet = database.create_transfer_transaction(from_wallet['id'], to_wallet['id'], amount, message.id)

        if updated_from_wallet and updated_to_wallet:
            embed = discord.Embed(title="🔃 振替が完了したよ！", color=0x3498DB)
            embed.add_field(name="移動金額", value=f"{amount:,}円", inline=False)
            embed.add_field(name=f"💳 {updated_from_wallet['name']}の残高", value=f"{updated_from_wallet['balance']:,}円", inline=True)
            embed.add_field(name=f"💳 {updated_to_wallet['name']}の残高", value=f"{updated_to_wallet['balance']:,}円", inline=True)
            await message.channel.send(embed=embed)
        else:
            await message.channel.send("❗ ごめん、振替処理中にエラーが起きちゃった…。")
        return

async def process_transaction(message, transaction_details, wallet):
    amount = transaction_details['amount']
    trans_type = transaction_details['transaction_type']
    category = transaction_details['category']
    if trans_type == 'income':
        new_balance = wallet['balance'] + amount
    else:
        new_balance = wallet['balance'] - amount
    database.add_transaction(wallet['id'], trans_type, category, amount, message.id)
    database.update_wallet_balance(wallet['id'], new_balance)
    embed = discord.Embed(title="✅ 記録したよ！", color=0x58A6FF)
    embed.add_field(name="財布", value=wallet['name'], inline=False)
    embed.add_field(name=category, value=f"{amount:,}円", inline=False)
    embed.add_field(name="残高", value=f"{new_balance:,}円", inline=False)
    await message.channel.send(embed=embed)

if __name__ == "__main__":
    if not config.DISCORD_TOKEN:
        print("エラー: DiscordのBotトークンが設定されていません。")
        print(".envファイルを作成し、DISCORD_TOKEN=\"あなたのトークン\" を記述してください。")
    else:
        client.run(config.DISCORD_TOKEN)