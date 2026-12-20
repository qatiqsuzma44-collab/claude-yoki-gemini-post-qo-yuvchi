"""
Bir martalik yordamchi skript: GitHub Secrets (TG_SESSION) uchun Telethon StringSession olish.
Kompyuteringizda bir marta ishga tushiring: python get_session.py
"""

from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input("TG_API_ID ni kiriting: ").strip())
api_hash = input("TG_API_HASH ni kiriting: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    print("\n--- QUYIDAGI QATORNI NUSXALAB GITHUB SECRETS (TG_SESSION) GA QO'YING ---\n")
    print(client.session.save())
    print("\n------------------------------------------------------------------------")
