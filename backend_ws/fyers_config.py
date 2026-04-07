"""
Fyers API Configuration and Helper Functions
"""
from fyers_apiv3 import fyersModel
from typing import Optional, Dict, Any
import os
import json
from dotenv import load_dotenv

# Load .env file at the earliest
load_dotenv()

# Determine config file based on environment
APP_ENV = os.getenv("APP_ENV", "production").lower()
if APP_ENV == "local":
    CONFIG_FILE = "fyers_credentials.local.json"
else:
    CONFIG_FILE = "fyers_credentials.production.json"

print(f"DEBUG: APP_ENV={APP_ENV}, Using config: {CONFIG_FILE}")

def load_config():
    """Load Fyers credentials from fyers_credentials.json"""
    default_config = {
        "client_id": "5GXZ20FQ6G-200",
        "secret_key": "k0jsJd4aSfv8PNtn",
        "redirect_uri": "http://188.241.61.69/fyers/callback",
        "dashboard_url": "http://188.241.61.69/live-terminal",
        "email_sender": "amolsatav111@gmail.com",
        "email_password": "mladqxnisdanwjwx",
        "receiver_email": "amolsatav111@gmail.com",
        "smtp_server": "smtp.gmail.com",
        "smtp_port": 587,
        "whatsapp_sid": "your-twilio-sid",
        "whatsapp_auth_token": "your-twilio-token",
        "whatsapp_from": "whatsapp:+14155238886",
        "whatsapp_to": "whatsapp:+910000000000"
    }
    
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                config = json.load(f)
                return (
                    config.get("client_id", default_config["client_id"]),
                    config.get("secret_key", default_config["secret_key"]),
                    config.get("redirect_uri", default_config["redirect_uri"]),
                    config.get("dashboard_url", default_config["dashboard_url"]),
                    config.get("email_sender", default_config["email_sender"]),
                    config.get("email_password", default_config["email_password"]),
                    config.get("receiver_email", default_config["receiver_email"]),
                    config.get("smtp_server", default_config["smtp_server"]),
                    config.get("smtp_port", default_config["smtp_port"]),
                    config.get("whatsapp_sid", default_config["whatsapp_sid"]),
                    config.get("whatsapp_auth_token", default_config["whatsapp_auth_token"]),
                    config.get("whatsapp_from", default_config["whatsapp_from"]),
                    config.get("whatsapp_to", default_config["whatsapp_to"])
                )
        except Exception as e:
            print(f"Warning: Could not read {CONFIG_FILE}: {e}")
            
    return (
        os.getenv("FYERS_CLIENT_ID", default_config["client_id"]),
        os.getenv("FYERS_SECRET_KEY", default_config["secret_key"]),
        os.getenv("FYERS_REDIRECT_URI", default_config["redirect_uri"]),
        os.getenv("FRONTEND_DASHBOARD_URL", default_config["dashboard_url"]),
        os.getenv("EMAIL_SENDER", default_config["email_sender"]),
        os.getenv("EMAIL_PASSWORD", default_config["email_password"]),
        os.getenv("RECEIVER_EMAIL", default_config["receiver_email"]),
        os.getenv("SMTP_SERVER", default_config["smtp_server"]),
        int(os.getenv("SMTP_PORT", default_config["smtp_port"])),
        os.getenv("WHATSAPP_SID", default_config["whatsapp_sid"]),
        os.getenv("WHATSAPP_AUTH_TOKEN", default_config["whatsapp_auth_token"]),
        os.getenv("WHATSAPP_FROM", default_config["whatsapp_from"]),
        os.getenv("WHATSAPP_TO", default_config["whatsapp_to"])
    )

FYERS_CLIENT_ID, FYERS_SECRET_KEY, FYERS_REDIRECT_URI, FRONTEND_DASHBOARD_URL, EMAIL_SENDER, EMAIL_PASSWORD, RECEIVER_EMAIL, SMTP_SERVER, SMTP_PORT, WHATSAPP_SID, WHATSAPP_AUTH_TOKEN, WHATSAPP_FROM, WHATSAPP_TO = load_config()

# Environment-based dashboard status display
if APP_ENV == "local":
    print("Running in LOCAL environment. Dashboard URL relative to config.")
else:
    print(f"Running in {APP_ENV.upper()} environment. Using configured dashboard URL: {FRONTEND_DASHBOARD_URL}")
TOKEN_FILE = "fyers_token.txt"

# Application Login Credentials — read from environment (never hard-code in source)
APP_USERNAME = os.getenv("APP_USERNAME", "Amol7588")
APP_PASSWORD = os.getenv("APP_PASSWORD", "Amol@9021")

# Global Fyers session
fyers_session: Optional[fyersModel.FyersModel] = None


def initialize_fyers(access_token: str) -> fyersModel.FyersModel:
    """
    Initialize Fyers API session and persist the token
    """
    global fyers_session
    print("DEBUG: Initializing Fyers instance...")
    
    # Ensure logs directory exists for Fyers SDK
    os.makedirs("logs", exist_ok=True)
    
    if not access_token:
        raise ValueError("Access token is required.")
    
    fyers_session = fyersModel.FyersModel(
        client_id=FYERS_CLIENT_ID,
        token=access_token,
        log_path="logs"
    )
    
    # Persist the token so it survives server reloads
    try:
        with open(TOKEN_FILE, "w") as f:
            f.write(access_token)
            print(f"DEBUG: Token saved to {TOKEN_FILE}")
    except Exception as e:
        print(f"Warning: Could not save token to file: {e}")
        
    return fyers_session

def load_persisted_session():
    """Load session from persisted token file on startup and validate it"""
    global fyers_session
    if os.path.exists(TOKEN_FILE):
        print(f"DEBUG: Found {TOKEN_FILE}, attempting to restore session...")
        os.makedirs("logs", exist_ok=True)
        try:
            with open(TOKEN_FILE, "r") as f:
                token = f.read().strip()
                if token:
                    test_session = fyersModel.FyersModel(
                        client_id=FYERS_CLIENT_ID,
                        token=token,
                        log_path="logs"
                    )
                    # Validate the token immediately on startup
                    try:
                        profile = test_session.get_profile()
                        if profile and profile.get('s') == 'error':
                            print(f"Fyers token is invalid or expired: {profile.get('message')}")
                            # Token invalid, delete it
                            os.remove(TOKEN_FILE)
                            fyers_session = None
                        else:
                            # Token is valid
                            fyers_session = test_session
                            print("Fyers session restored and validated from persisted token")
                    except Exception as ve:
                        print(f"Error validating Fyers token on startup: {ve}")
                        # In case of network error, keep it loaded but might fail later
                        fyers_session = test_session
                else:
                    print("DEBUG: Token file is empty")
        except Exception as e:
            print(f"Could not restore Fyers session: {e}")
    else:
        print(f"DEBUG: No {TOKEN_FILE} found")


def logout():
    """Clear the current session and delete the token file"""
    global fyers_session
    fyers_session = None
    if os.path.exists(TOKEN_FILE):
        try:
            os.remove(TOKEN_FILE)
            print(f"DEBUG: Token file {TOKEN_FILE} deleted")
        except Exception as e:
            print(f"Warning: Could not delete token file: {e}")


def get_access_token() -> str:
    """Read the current access token from the token file or active session"""
    global fyers_session
    if fyers_session and fyers_session.token:
        return fyers_session.token
    
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r") as f:
                return f.read().strip()
        except:
            return ""
    return ""


def get_fyers_session() -> fyersModel.FyersModel:
    """Get the current Fyers session"""
    global fyers_session
    
    if fyers_session is None:
        raise ValueError("Fyers session not initialized. Please authenticate first.")
    
    return fyers_session


def is_authenticated() -> bool:
    """Check if Fyers API is authenticated and token is valid"""
    global fyers_session
    if fyers_session is None:
        return False
        
    try:
        # Validate the token. Only returning True if validation succeeds.
        profile = fyers_session.get_profile()
        if profile and profile.get('s') == 'error':
            err_code = profile.get('code')
            print(f"DEBUG: Fyers token validation failed (code {err_code}): {profile.get('message')}")
            # If the error indicates invalid/expired token (-15, -16, -8), clear the session
            if err_code in [-15, -16, -8]:
                logout()
            return False
        return True
    except Exception as e:
        print(f"DEBUG: Error validating token in is_authenticated: {e}")
        # Return False on error so frontend forces a re-login if the token is completely broken
        return False

# Auto-load session on startup to ensure persistence after reloads
load_persisted_session()

def get_email_config():
    """Returns the email configuration for alerts"""
    return EMAIL_SENDER, EMAIL_PASSWORD, RECEIVER_EMAIL, SMTP_SERVER, SMTP_PORT

def get_whatsapp_config():
    """Returns the WhatsApp configuration for alerts"""
    return WHATSAPP_SID, WHATSAPP_AUTH_TOKEN, WHATSAPP_FROM, WHATSAPP_TO

