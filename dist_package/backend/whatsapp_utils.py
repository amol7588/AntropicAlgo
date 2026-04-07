from twilio.rest import Client
import fyers_config

def send_whatsapp_alert(trade_data, alert_type="ENTRY"):
    """
    Send a WhatsApp notification for Entry or Exit alerts using Twilio
    """
    sid, token, whatsapp_from, whatsapp_to = fyers_config.get_whatsapp_config()
    
    if not sid or not token or "your-twilio" in sid:
        print("WhatsApp credentials not configured. Skipping WhatsApp alert.")
        return False
        
    try:
        client = Client(sid, token)
        
        if alert_type == "ENTRY":
            message = f"""🚀 *SMC SIGNAL: {trade_data['type'].upper()}*
🎯 Entry: {trade_data['entry']}
📈 Strike: {trade_data['strike_price']}
🏁 Target: {trade_data['target']}
🛡️ SL: {trade_data['sl']}
📦 Qty: {trade_data['quantity']}
⏰ Time: {trade_data['entry_time']}"""
        else:
            message = f"""✅ *SMC EXIT: {trade_data['outcome']}*
💰 Points: {trade_data['points']}
📊 Exit Spot: {trade_data['exit_price']}
⏰ Time: {trade_data['exit_time']}"""
        
        msg = client.messages.create(
            body=message,
            from_=whatsapp_from,
            to=whatsapp_to
        )
        
        print(f"✅ WhatsApp {alert_type} alert sent: {msg.sid}")
        return True
    except Exception as e:
        print(f"❌ Failed to send WhatsApp alert: {str(e)}")
        return False
