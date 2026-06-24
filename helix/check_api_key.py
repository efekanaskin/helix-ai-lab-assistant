"""Run: python check_api_key.py — verifies GEMINI_API_KEY is visible to HELIX."""

import os
import sys

from services.load_env import env_file_used, load_helix_env

load_helix_env()

key = os.environ.get("GEMINI_API_KEY", "").strip()
env_path = env_file_used()

if not key:
    print("HATA: GEMINI_API_KEY bulunamadi.")
    print()
    print("Cozum — .env dosyasini su konumlardan BIRINE koy:")
    print("  c:\\Users\\dell\\Desktop\\helix_cursor\\.env")
    print("  c:\\Users\\dell\\Desktop\\helix_cursor\\helix\\.env")
    print()
    print("Icinde tek satir (tirnak yok):")
    print("  GEMINI_API_KEY=AIzaSy...")
    if env_path:
        print(f"\nBulunan .env okunamadi veya key satiri yok: {env_path}")
    else:
        print("\nHic .env dosyasi bulunamadi.")
    sys.exit(1)

masked = key[:8] + "..." + key[-4:] if len(key) > 12 else "***"
print(f"OK: Key yuklendi ({masked})")
if env_path:
    print(f"    Dosya: {env_path}")
print("Simdi: python app.py")
