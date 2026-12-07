DEVENDRA PANEL STORE - PATCH NOTES

Reference source reviewed:
- Panel_Army_Store_PID_Admin_Button_Fix.zip (mymainPA-main/main.py, famgateway.py)

Changes:
1. Disabled Telegram custom-emoji IDs globally. All emoji placeholders now render ordinary Unicode emoji and button custom emoji IDs are omitted, so no Telegram Premium/custom-emoji dependency remains.
2. Normalized mathematical bold Unicode text in saved UI templates to regular text.
3. Normalized escaped literal \\n sequences in saved UI templates to real line breaks.
4. Fixed literal \\n sequences in product/category/admin prompt strings in source code.
5. Hardened My Profile callback: creates a minimal user row if absent, handles DB/read failures, falls back to sending a new message if editing fails, and answers the callback.
6. Updated FamGateway order request to include api_key in the JSON body, matching the Panel Army FamGateway client.
7. Wallet top-up payment flow now prefers FamGateway qr_url and sends it as a Telegram photo with payment details and verify/cancel controls. If provider supplies only checkout_url or photo sending fails, it provides the payment page fallback.

No database reset or destructive migration was added. Existing transaction and order data are preserved.

Validation:
- Python compile check passed.
- No live FamGateway payment or Telegram delivery test was possible in this environment.
