from email_utils import send_signal_email
from datetime import datetime

test_trade = {
    "type": "bullish",
    "strike_price": "NIFTY24FEB22000CE",
    "entry": 22150.50,
    "target": 22170.50,
    "sl": 22110.50,
    "quantity": 50,
    "option_entry": 125.40,
    "entry_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
}

print("🚀 Sending test email alert...")
success = send_signal_email(test_trade)

if success:
    print("✅ Sample email sent successfully!")
else:
    print("❌ Failed to send sample email. Please check your credentials in fyers_credentials.json")
