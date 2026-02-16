import os
import re
import requests
from pathlib import Path
from dotenv import load_dotenv
from twilio.rest import Client

load_dotenv()

# Config
ACCESS_TOKEN = os.getenv("LINKEDIN_ACCESS_TOKEN")
PERSON_ID = os.getenv("LINKEDIN_PERSON_ID")
VAULT_BASE = Path(__file__).parent / "vault"  # Using relative path
APPROVED_DIR = VAULT_BASE / "Approved"
DONE_DIR = VAULT_BASE / "Done"

# Twilio Config
TWILIO_SID = os.getenv('TWILIO_ACCOUNT_SID')
TWILIO_TOKEN = os.getenv('TWILIO_AUTH_TOKEN')
FROM_WHATSAPP = f"whatsapp:{os.getenv('TWILIO_WHATSAPP_NUMBER')}"
CEO_PHONE = f"whatsapp:{os.getenv('CEO_PHONE_NUMBER')}"
twilio_client = Client(TWILIO_SID, TWILIO_TOKEN)

def send_whatsapp_status(message):
    try:
        twilio_client.messages.create(body=message, from_=FROM_WHATSAPP, to=CEO_PHONE)
        print("📲 WhatsApp notification sent!")
    except Exception as e:
        print(f"⚠️ WhatsApp Notify Error: {e}")

def publish_to_linkedin(text, image_path=None):
    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}",
        "X-Restli-Protocol-Version": "2.0.0"
    }
    author = f"urn:li:person:{PERSON_ID}"

    print(f"DEBUG: Using ACCESS_TOKEN: {ACCESS_TOKEN[:20]}..." if ACCESS_TOKEN else "DEBUG: ACCESS_TOKEN is None!")
    print(f"DEBUG: Using PERSON_ID: {PERSON_ID}")
    print(f"DEBUG: Author URN: {author}")
    # Avoid printing text with emojis directly to console
    clean_text = text.encode('ascii', errors='ignore').decode('ascii')
    print(f"DEBUG: Text to post: {clean_text[:100]}...")

    asset_id = None
    if image_path and os.path.exists(image_path):
        try:
            print(f"Uploading image: {image_path}")
            reg_url = "https://api.linkedin.com/v2/assets?action=registerUpload"
            reg_payload = {
                "registerUploadRequest": {
                    "recipes": ["urn:li:digitalmediaRecipe:feedshare-image"],
                    "owner": author,
                    "serviceRelationships": [{"relationshipType": "OWNER", "identifier": "urn:li:userGeneratedContent"}]
                }
            }
            reg_res = requests.post(reg_url, headers=headers, json=reg_payload).json()
            upload_url = reg_res['value']['uploadMechanism']['com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest']['uploadUrl']
            asset_id = reg_res['value']['asset']

            with open(image_path, 'rb') as f:
                requests.put(upload_url, data=f, headers={"Authorization": f"Bearer {ACCESS_TOKEN}"})
            print("Image uploaded successfully!")
        except Exception as e:
            print(f"Image Upload Error: {str(e).encode('ascii', errors='ignore').decode('ascii')}")
            asset_id = None

    post_url = "https://api.linkedin.com/v2/ugcPosts"
    post_data = {
        "author": author,
        "lifecycleState": "PUBLISHED",
        "specificContent": {
            "com.linkedin.ugc.ShareContent": {
                "shareCommentary": {"text": text},
                "shareMediaCategory": "IMAGE" if asset_id else "NONE",
            }
        },
        "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"}
    }

    if asset_id:
        post_data["specificContent"]["com.linkedin.ugc.ShareContent"]["media"] = [
            {"status": "READY", "media": asset_id, "title": {"text": "AI Generated Visual"}}
        ]

    print(f"DEBUG: Making POST request to {post_url}")
    print(f"DEBUG: Headers: {headers}")
    # Avoid printing payload with emojis directly to console
    clean_payload = str(post_data).encode('ascii', errors='ignore').decode('ascii')
    print(f"DEBUG: Payload: {clean_payload}")
    
    response = requests.post(post_url, headers=headers, json=post_data)
    print(f"DEBUG: Response Status Code: {response.status_code}")
    print(f"DEBUG: Response Text: {response.text.encode('ascii', errors='ignore').decode('ascii')}")
    
    return response.status_code in [200, 201], response.text

def process_queue():
    print(f"[DEBUG] Checking for files in: {APPROVED_DIR}")
    approved_files = list(APPROVED_DIR.glob("*.md"))
    print(f"[DEBUG] Found {len(approved_files)} files to process: {[f.name for f in approved_files]}")
    
    for md_file in approved_files:
        print(f"[PROCESSING] {md_file.name}")
        content = md_file.read_text(encoding="utf-8")

        # 1. Image extract karna
        img_match = re.search(r'image_url:\s*"(.*?)"', content)
        image_path = img_match.group(1) if img_match else None

        try:
            # 2. Robust Content Extraction logic
            if "## Post Content" in content:
                # Text ko headings ke darmiyan se ya end tak uthao
                post_body = content.split("## Post Content")[1].split("## Image Details")[0]
                # Agar section khali hai (jesa pichli baar line 15 par tha), to heading ke baad ka sab uthao
                if not post_body.strip():
                    post_body = content.split("## Post Content")[1]
            else:
                # Remove YAML frontmatter if present
                if content.startswith("---"):
                    # Find the end of the YAML frontmatter
                    parts = content.split("---", 2)
                    if len(parts) >= 3:
                        post_body = parts[2]  # Content after the second ---
                    else:
                        post_body = content
                else:
                    post_body = content

            # Cleanup: Extra characters aur lines hatana
            post_body = re.sub(r'^---\s*\n.*?\n---\s*\n', '', post_body, flags=re.DOTALL)  # Remove any remaining frontmatter
            post_body = post_body.strip()
            post_body = post_body[:2990]

            if not post_body:
                print(f"[WARNING] No content found in {md_file.name}. Skipping.")
                continue

            # Clean up any problematic characters for Windows encoding
            post_body = post_body.encode('utf-8', errors='ignore').decode('utf-8')

            # 3. Publish
            success, msg = publish_to_linkedin(post_body, image_path)

            if success:
                print(f"[SUCCESS] Posted successfully!")
                # Post live hone ka WhatsApp confirm
                alert_msg = f"*LinkedIn Update:* Your post '{md_file.name}' is now LIVE with content and image!"
                try:
                    send_whatsapp_status(alert_msg)
                except Exception as e:
                    print(f"[WARNING] WhatsApp notification failed: {e}")

                DONE_DIR.mkdir(parents=True, exist_ok=True)
                md_file.rename(DONE_DIR / md_file.name)
            else:
                print(f"[ERROR] LinkedIn Error: {msg}")
                try:
                    send_whatsapp_status(f"*LinkedIn Error:* Failed to post {md_file.name}")
                except Exception as e:
                    print(f"[WARNING] WhatsApp notification failed: {e}")
        except Exception as e:
            print(f"[ERROR] Processing Error: {e}")

if __name__ == "__main__":
    process_queue()