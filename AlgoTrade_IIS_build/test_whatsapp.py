from whatsapp_utils import send_whatsapp_alert
from datetime import datetime

test_trade = {
    "type": "bullish",
    "strike_price": "NIFTY24FEB22000CE",
    "entry": 22150.50,
    "target": 22170.50,
    "sl": 22110.50,
    "quantity": 50,
    "option_entry": 125.40,
    "entry_time": datetime.now().strftime("%H:%M:%S")
}

print("🚀 Sending test WhatsApp alert...")
success = send_whatsapp_alert(test_trade)

if success:
    print("✅ Sample WhatsApp sent successfully!")
else:
    print("❌ Failed to send sample WhatsApp. Please check your Twilio credentials in fyers_credentials.json")
