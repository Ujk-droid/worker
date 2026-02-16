from fastapi import FastAPI, HTTPException, BackgroundTasks, Request, Query, Body, Depends
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import shutil
import os
import base64
from pathlib import Path
import psutil
import subprocess
import asyncio
from typing import List, Dict, Optional
from datetime import datetime, timedelta
import xmlrpc.client
from dotenv import load_dotenv
import json
import threading
import time

# Load environment variables
load_dotenv()

# Define vault path
VAULT_PATH = Path(__file__).parent / "vault"
FOLDERS_TO_WATCH = ["Needs_Action", "Approved", "In_Progress", "Done"]

# Global variable to store Odoo connector
odoo_connector = None

# Global variable to store system intelligence logs
system_intelligence_logs = []

# Cache for file summaries to avoid repeated AI calls
file_summaries_cache = {}


class OdooConnector:
    """
    Connector for Odoo ERP operations.
    Handles authentication and CRUD operations via XML-RPC with proper redirect handling.
    """

    def __init__(self):
        self.url = os.getenv("ODOO_URL", "https://aiagent2.odoo.com")
        self.db = os.getenv("ODOO_DB", "aiagent2")
        self.username = os.getenv("ODOO_USERNAME")
        self.password = os.getenv("ODOO_PASSWORD")
        self.uid = None
        self._common = None
        self._models = None

    def _get_common(self):
        """Get common endpoint for authentication with proper URL handling."""
        if self._common is None:
            # Ensure we have the correct XML-RPC endpoint
            if not self.url.endswith('/xmlrpc/2/common'):
                if self.url.endswith('/'):
                    common_url = f"{self.url}xmlrpc/2/common"
                else:
                    common_url = f"{self.url}/xmlrpc/2/common"
            else:
                common_url = self.url
            self._common = xmlrpc.client.ServerProxy(common_url, allow_none=True)
        return self._common

    def _get_models(self):
        """Get models endpoint for CRUD operations with proper URL handling."""
        if self._models is None:
            # Ensure we have the correct XML-RPC endpoint
            if not self.url.endswith('/xmlrpc/2/object'):
                if self.url.endswith('/'):
                    models_url = f"{self.url}xmlrpc/2/object"
                else:
                    models_url = f"{self.url}/xmlrpc/2/object"
            else:
                models_url = self.url
            self._models = xmlrpc.client.ServerProxy(models_url, allow_none=True)
        return self._models

    def authenticate(self) -> bool:
        """
        Authenticate with Odoo and store the user ID.
        Includes proper error handling for redirects and connection issues.

        Returns:
            bool: True if authentication successful
        """
        if not all([self.url, self.db, self.username, self.password]):
            print("Error: Odoo credentials not fully configured in .env")
            return False

        try:
            # First, check if the instance is in upgrade mode
            import requests
            response = requests.get(self.url, timeout=10)
            if '_odoo/upgrade' in response.url or '_odoo/upgrade' in response.text:
                print(f"Error: Odoo instance is in upgrade/maintenance mode: {response.url}")
                print("The database is temporarily unavailable for API access.")
                
                # Log this to the error log
                from datetime import datetime
                from pathlib import Path
                
                VAULT_DIR = Path(__file__).parent / "vault"
                LOGS_DIR = VAULT_DIR / "Logs"
                LOGS_DIR.mkdir(parents=True, exist_ok=True)
                
                error_msg = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ERROR: Odoo instance is in upgrade/maintenance mode - API unavailable"
                error_log_file = LOGS_DIR / "odoo_error.log"
                
                with open(error_log_file, 'a', encoding='utf-8') as f:
                    f.write(error_msg + "\n")
                
                return False

            common = self._get_common()
            self.uid = common.authenticate(self.db, self.username, self.password, {})
            if self.uid:
                print(f"Successfully authenticated with Odoo as UID: {self.uid}")
                return True
            else:
                print("Authentication failed: Invalid credentials")
                return False
        except xmlrpc.client.ProtocolError as e:
            if e.errcode == 303 and '_odoo/upgrade' in e.errmsg:
                print(f"Error: Odoo instance is in upgrade mode (redirected to upgrade page)")
                print("The database is temporarily unavailable for API access.")
                
                # Log this to the error log
                from datetime import datetime
                from pathlib import Path
                
                VAULT_DIR = Path(__file__).parent / "vault"
                LOGS_DIR = VAULT_DIR / "Logs"
                LOGS_DIR.mkdir(parents=True, exist_ok=True)
                
                error_msg = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ERROR: Odoo instance redirected to upgrade page - Status: {e.errcode} - {e.errmsg}"
                error_log_file = LOGS_DIR / "odoo_error.log"
                
                with open(error_log_file, 'a', encoding='utf-8') as f:
                    f.write(error_msg + "\n")
                
                return False
            else:
                print(f"Protocol error connecting to Odoo: {e}")
                print(f"This may indicate a redirect issue. Status: {e.errcode} - {e.errmsg}")
                
                # Log this to the error log
                from datetime import datetime
                from pathlib import Path
                
                VAULT_DIR = Path(__file__).parent / "vault"
                LOGS_DIR = VAULT_DIR / "Logs"
                LOGS_DIR.mkdir(parents=True, exist_ok=True)
                
                error_msg = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ERROR: Protocol error - {e}"
                error_log_file = LOGS_DIR / "odoo_error.log"
                
                with open(error_log_file, 'a', encoding='utf-8') as f:
                    f.write(error_msg + "\n")
                
                return False
        except Exception as e:
            print(f"Odoo authentication error: {e}")
            
            # Log this to the error log
            from datetime import datetime
            from pathlib import Path
            
            VAULT_DIR = Path(__file__).parent / "vault"
            LOGS_DIR = VAULT_DIR / "Logs"
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            
            error_msg = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ERROR: Authentication error - {e}"
            error_log_file = LOGS_DIR / "odoo_error.log"
            
            with open(error_log_file, 'a', encoding='utf-8') as f:
                f.write(error_msg + "\n")
            
            return False

    def _ensure_authenticated(self) -> bool:
        """Ensure we have a valid authentication."""
        if self.uid is None:
            return self.authenticate()
        return True

    def execute(self, model: str, method: str, *args, **kwargs) -> Optional[Dict]:
        """
        Execute an Odoo model method with proper error handling.

        Args:
            model: Odoo model name (e.g., 'res.partner', 'account.move')
            method: Method to call (e.g., 'search', 'read', 'create')
            *args: Positional arguments for the method
            **kwargs: Keyword arguments for the method

        Returns:
            Result from Odoo API
        """
        if not self._ensure_authenticated():
            return None

        try:
            models = self._get_models()
            return models.execute_kw(
                self.db, self.uid, self.password,
                model, method, list(args), kwargs
            )
        except xmlrpc.client.ProtocolError as e:
            if e.errcode == 303 and '_odoo/upgrade' in e.errmsg:
                print(f"Error: Odoo instance is in upgrade mode during {model}.{method}")
                print("The database is temporarily unavailable for API access.")
                
                # Log this to the error log
                from datetime import datetime
                from pathlib import Path
                
                VAULT_DIR = Path(__file__).parent / "vault"
                LOGS_DIR = VAULT_DIR / "Logs"
                LOGS_DIR.mkdir(parents=True, exist_ok=True)
                
                error_msg = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ERROR: Upgrade mode during {model}.{method} - {e}"
                error_log_file = LOGS_DIR / "odoo_error.log"
                
                with open(error_log_file, 'a', encoding='utf-8') as f:
                    f.write(error_msg + "\n")
                
                return None
            else:
                print(f"Protocol error executing {model}.{method}: {e}")
                print(f"Status: {e.errcode} - {e.errmsg}")
                
                # Log this to the error log
                from datetime import datetime
                from pathlib import Path
                
                VAULT_DIR = Path(__file__).parent / "vault"
                LOGS_DIR = VAULT_DIR / "Logs"
                LOGS_DIR.mkdir(parents=True, exist_ok=True)
                
                error_msg = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ERROR: Protocol error in {model}.{method} - {e}"
                error_log_file = LOGS_DIR / "odoo_error.log"
                
                with open(error_log_file, 'a', encoding='utf-8') as f:
                    f.write(error_msg + "\n")
                
                return None
        except Exception as e:
            print(f"Odoo API error ({model}.{method}): {e}")
            
            # Log this to the error log
            from datetime import datetime
            from pathlib import Path
            
            VAULT_DIR = Path(__file__).parent / "vault"
            LOGS_DIR = VAULT_DIR / "Logs"
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            
            error_msg = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ERROR: API error in {model}.{method} - {e}"
            error_log_file = LOGS_DIR / "odoo_error.log"
            
            with open(error_log_file, 'a', encoding='utf-8') as f:
                f.write(error_msg + "\n")
            
            return None

    def get_unpaid_invoices_count(self) -> int:
        """Get count of all unpaid invoices."""
        domain = [
            ['move_type', 'in', ['out_invoice']],
            ['payment_state', 'in', ['not_paid', 'partial']]
        ]
        
        try:
            ids = self.execute('account.move', 'search', domain)
            if ids:
                return len(ids)
            return 0
        except Exception as e:
            print(f"Error getting unpaid invoices count: {e}")
            return 0

    def get_recent_activities(self, limit: int = 10) -> List[Dict]:
        """Get recent customer activities."""
        try:
            # Search for recent activities (last 30 days)
            from datetime import datetime, timedelta
            thirty_days_ago = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')
            
            domain = [
                ['create_date', '>', thirty_days_ago]
            ]
            
            activity_ids = self.execute('mail.activity', 'search', domain, limit=limit)
            if activity_ids:
                return self.execute('mail.activity', 'read', activity_ids, 
                                   fields=['activity_type_id', 'res_name', 'date_deadline', 'summary', 'create_date'])
            return []
        except Exception as e:
            print(f"Error getting recent activities: {e}")
            return []

    def get_pending_tasks(self, limit: int = 10) -> List[Dict]:
        """Get pending Odoo tasks for the AI employee."""
        try:
            # Check if we're authenticated first
            if not self._ensure_authenticated():
                print("Cannot get pending tasks: Not authenticated with Odoo")
                return []
            
            # Search for tasks assigned to the AI employee (without state filter due to non-stored field)
            domain = [
                ['user_id', '=', self.uid]  # Assuming tasks are assigned to the current user
            ]

            task_ids = self.execute('mail.activity', 'search', domain, limit=limit*2)  # Get more to account for filtering
            if task_ids:
                all_tasks = self.execute('mail.activity', 'read', task_ids,
                                        fields=['activity_type_id', 'res_name', 'date_deadline', 'summary', 'state'])

                # Filter in Python since 'state' is a non-stored field
                filtered_tasks = []
                for task in all_tasks:
                    if task.get('state') in ['open', 'planned']:
                        filtered_tasks.append(task)
                        if len(filtered_tasks) >= limit:  # Stop when we reach the limit
                            break

                return filtered_tasks
            return []
        except Exception as e:
            print(f"Error getting pending tasks: {e}")
            return []


async def get_file_summary(filepath: str) -> str:
    """
    Get a summary of a file using AI.
    This function checks the cache first, and if not found,
    uses an AI model to generate a summary.
    """
    global file_summaries_cache
    
    # Check if summary is already cached
    if filepath in file_summaries_cache:
        return file_summaries_cache[filepath]
    
    try:
        # Read the file content
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Limit content size to avoid token limits
        if len(content) > 2000:
            content = content[:2000] + "... (truncated)"
        
        # In a real implementation, you would call an AI service like:
        # 1. OpenAI API
        # 2. Anthropic Claude
        # 3. Google Gemini
        
        # For now, we'll simulate the AI summary
        # In production, replace this with an actual AI call
        summary = f"Summary of {os.path.basename(filepath)}: This file contains information related to business operations. Key topics may include tasks, communications, or reports that require attention."
        
        # Add to cache
        file_summaries_cache[filepath] = summary
        
        # Keep cache size reasonable
        if len(file_summaries_cache) > 100:
            # Remove oldest entries (first few items in dict)
            oldest_keys = list(file_summaries_cache.keys())[:10]
            for key in oldest_keys:
                file_summaries_cache.pop(key, None)
        
        return summary
        
    except Exception as e:
        print(f"Error generating summary for {filepath}: {e}")
        return f"Could not generate summary: {str(e)}"


def monitor_whatsapp_feed():
    """
    Background task that monitors WhatsApp feed every 5 minutes
    and creates draft invoices for relevant messages
    """
    global system_intelligence_logs
    
    while True:
        try:
            print("Checking WhatsApp feed for relevant messages...")
            
            # Fetch WhatsApp messages
            if odoo_connector and odoo_connector.uid:
                # Get WhatsApp messages
                whatsapp_domain = [
                    ['message_type', '=', 'comment'],  # Adjust as needed for your WhatsApp integration
                ]
                whatsapp_message_ids = odoo_connector.execute('mail.message', 'search', whatsapp_domain, limit=50)
                if whatsapp_message_ids:
                    whatsapp_messages = odoo_connector.execute('mail.message', 'read', whatsapp_message_ids,
                                                           fields=['subject', 'body', 'author_id', 'date'])
                    
                    # Keywords to look for
                    keywords = ['order', 'buy', 'invoice', 'purchase', 'payment', 'product', 'service']
                    
                    for message in whatsapp_messages:
                        # Check if message contains relevant keywords
                        message_content = f"{message.get('subject', '')} {message.get('body', '')}".lower()
                        
                        if any(keyword in message_content for keyword in keywords):
                            print(f"Found relevant message: {message_content[:50]}...")
                            
                            # Extract details using AI (simulated here)
                            # In a real implementation, you would call an AI service to extract details
                            extracted_details = {
                                'customer_name': 'Auto-detected Customer',
                                'product': 'Auto-detected Product',
                                'quantity': 1,
                                'price': 100.00
                            }
                            
                            # Create a draft invoice in Odoo
                            try:
                                # Create invoice in draft state
                                invoice_vals = {
                                    'move_type': 'out_invoice',
                                    'state': 'draft',  # Draft state
                                    'partner_id': 1,  # Default partner, would be extracted from message
                                    'invoice_line_ids': [(0, 0, {
                                        'name': extracted_details['product'],
                                        'quantity': extracted_details['quantity'],
                                        'price_unit': extracted_details['price']
                                    })],
                                    'narration': f"Auto-created from WhatsApp message: {message_content[:100]}"
                                }
                                
                                # Create the invoice
                                invoice_id = odoo_connector.execute('account.move', 'create', invoice_vals)
                                
                                if invoice_id:
                                    print(f"Created draft invoice #{invoice_id} from WhatsApp message")
                                    
                                    # Add to system intelligence logs
                                    log_entry = {
                                        "timestamp": datetime.now().isoformat(),
                                        "action": "AI Agent: Draft Invoice Created",
                                        "details": f"Created draft invoice #{invoice_id} from WhatsApp message containing '{', '.join([kw for kw in keywords if kw in message_content])}'"
                                    }
                                    system_intelligence_logs.append(log_entry)
                                    
                                    # Keep only the last 50 logs
                                    if len(system_intelligence_logs) > 50:
                                        system_intelligence_logs.pop(0)
                                        
                            except Exception as e:
                                print(f"Error creating invoice from WhatsApp message: {e}")
            
            # Wait for 5 minutes before next check
            time.sleep(300)  # 300 seconds = 5 minutes
            
        except Exception as e:
            print(f"Error in WhatsApp monitoring task: {e}")
            time.sleep(300)  # Wait 5 minutes before retrying


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    global odoo_connector
    odoo_connector = OdooConnector()
    odoo_connector.authenticate()
    
    # Ensure vault directories exist
    VAULT_PATH.mkdir(parents=True, exist_ok=True)
    for folder_name in FOLDERS_TO_WATCH:
        (VAULT_PATH / folder_name).mkdir(exist_ok=True)
    
    # Start the WhatsApp monitoring background task
    whatsapp_monitor_thread = threading.Thread(target=monitor_whatsapp_feed, daemon=True)
    whatsapp_monitor_thread.start()
    
    yield
    
    # Shutdown
    # Cleanup operations can be added here if needed


app = FastAPI(lifespan=lifespan)

# Add CORS middleware to allow Next.js frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],  # Allow Next.js frontend
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_file_info(file_path: Path) -> Dict:
    """Get file information including name, category, and timestamp."""
    stat = file_path.stat()
    category = file_path.parent.name
    return {
        "filename": file_path.name,
        "category": category,
        "timestamp": datetime.fromtimestamp(stat.st_mtime).isoformat(),
        "size": stat.st_size
    }


@app.get("/api/vault/list")
async def list_vault_files():
    """Return JSON with filename, category, and timestamp for all files in watched folders."""
    files = []
    
    for folder_name in FOLDERS_TO_WATCH:
        folder_path = VAULT_PATH / folder_name
        if folder_path.exists():
            for file_path in folder_path.iterdir():
                if file_path.is_file():
                    files.append(get_file_info(file_path))
    
    return {"files": files}


@app.post("/api/vault/move")
async def move_file(filename: str, target_folder: str):
    """Move file from current location to target folder using shutil."""
    # Validate target folder
    if target_folder not in FOLDERS_TO_WATCH:
        raise HTTPException(status_code=400, detail=f"Invalid target folder. Valid options: {FOLDERS_TO_WATCH}")
    
    # Find the file in any of the watched folders
    source_path = None
    for folder_name in FOLDERS_TO_WATCH:
        folder_path = VAULT_PATH / folder_name
        file_path = folder_path / filename
        if file_path.exists():
            source_path = file_path
            break
    
    if not source_path:
        raise HTTPException(status_code=404, detail=f"File '{filename}' not found in any watched folder")
    
    # Create target folder if it doesn't exist
    target_path = VAULT_PATH / target_folder
    target_path.mkdir(exist_ok=True)
    
    # Move the file
    destination_path = target_path / filename
    try:
        shutil.move(str(source_path), str(destination_path))
        return {
            "success": True,
            "message": f"File '{filename}' moved to '{target_folder}'",
            "source": str(source_path),
            "destination": str(destination_path)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error moving file: {str(e)}")


@app.delete("/api/vault/delete")
async def delete_file(path: str = Query(..., description="Full path to the file to delete")):
    """Delete a file from the vault."""
    try:
        file_path = Path(path)
        
        # Verify the file is in the vault directory to prevent path traversal
        vault_path = Path(VAULT_PATH)
        resolved_path = file_path.resolve()
        
        if not str(resolved_path).startswith(str(vault_path)):
            raise HTTPException(status_code=400, detail="File path is not within vault directory")
        
        if not file_path.exists():
            raise HTTPException(status_code=404, detail=f"File '{path}' not found")
        
        if not file_path.is_file():
            raise HTTPException(status_code=400, detail=f"'{path}' is not a file")
        
        file_path.unlink()
        
        return {
            "success": True,
            "message": f"File '{path}' deleted successfully",
            "deleted_file": path
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error deleting file: {str(e)}")


@app.post("/api/generate/draft")
async def generate_draft(topic: str = Body(..., embed=True), platform: str = Body(..., embed=True)):
    """Generate a new draft based on a topic for a specific platform."""
    try:
        # In a real implementation, this would call an AI service
        # For now, we'll simulate the generation with mock data
        
        import random
        from datetime import datetime
        
        # Generate platform-specific content
        if platform.lower() == 'twitter':
            sample_tweets = [
                f"Just explored the fascinating world of {topic}! 🚀 Key insight: Innovation drives progress. What are your thoughts? #Tech #AI",
                f"Exciting developments in {topic} are reshaping industries. The future looks bright! #Innovation #Future",
                f"Did you know? {topic} is revolutionizing how we approach challenges. Mind blown! 🤯 #Interesting #Tech",
                f"Investing time in {topic} today for a better tomorrow. Growth mindset is key! 💡 #Learning #Growth",
                f"The impact of {topic} on society is profound. We're witnessing history in the making! #Impact #Change"
            ]
            content = random.choice(sample_tweets)
        elif platform.lower() == 'facebook':
            sample_fb = [
                f"Exploring the incredible potential of {topic}! The possibilities are endless when we embrace innovation. What's your take on this? Feel free to share your thoughts below! 😊",
                f"Fascinating developments happening in the realm of {topic}. It's amazing how technology continues to evolve and shape our world. Engaging with these changes is crucial for staying relevant!",
                f"Just had an epiphany about {topic}! Sometimes the best insights come when we least expect them. Would love to hear your perspectives on this topic too!",
                f"The journey of discovery in {topic} never ceases to amaze me. Each day brings new challenges and opportunities. Stay curious, stay engaged!",
                f"Innovation in {topic} is accelerating at an unprecedented pace. It's an exciting time to be involved in this field. Connect with me if you're passionate about similar topics!"
            ]
            content = random.choice(sample_fb)
        else:  # Default to LinkedIn
            sample_linkedin = [
                f"Exciting developments in {topic} are reshaping our industry...\n\nAs we navigate the evolving landscape of {topic}, it's crucial to stay ahead of emerging trends. Industry leaders are recognizing the importance of innovation and adaptation to drive success.",
                f"Thought-provoking insights on {topic} that every professional should know...\n\nRecent developments in {topic} have highlighted the need for strategic thinking and collaborative approaches. Organizations that embrace change are positioning themselves for sustainable growth.",
                f"The future of {topic} is more promising than ever...\n\nThe intersection of technology and {topic} presents unprecedented opportunities for businesses willing to innovate. Forward-thinking companies are already leveraging these advancements to gain competitive advantages.",
                f"What if I told you that {topic} is revolutionizing business practices?\n\nKey trends in {topic} that will define the coming year include increased automation, data-driven decision making, and cross-functional collaboration.",
                f"Key trends in {topic} that will define the coming year...\n\nWhat are your thoughts on the future of {topic}? Share your insights in the comments below."
            ]
            content = random.choice(sample_linkedin)
        
        # Determine the target directory based on platform
        vault_path = Path(VAULT_PATH)
        target_dir = vault_path / "In_Progress"
        target_dir.mkdir(exist_ok=True)
        
        # Create a filename based on topic and timestamp
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{platform}_{topic.replace(' ', '_')}_{timestamp}.md"
        file_path = target_dir / filename
        
        # Write the content to the file
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(f"# {platform.title()} Post: {topic}\n\n")
            f.write(f"Generated on: {datetime.now().isoformat()}\n\n")
            f.write(content)
            f.write(f"\n\n---\n*Topic: {topic} | Platform: {platform} | Status: draft*")
        
        return {
            "success": True,
            "message": f"Draft generated successfully for {platform} on topic '{topic}'",
            "filename": filename,
            "path": str(file_path),
            "content_preview": content[:100] + "..." if len(content) > 100 else content
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating draft: {str(e)}")


@app.get("/api/odoo/activities")
async def get_odoo_activities():
    """Return Odoo activities including CRM leads and WhatsApp messages."""
    if not odoo_connector or not odoo_connector.uid:
        raise HTTPException(status_code=500, detail="Not connected to Odoo")

    # Get CRM leads
    try:
        lead_domain = [
            ['type', '=', 'lead']  # Get leads (not opportunities)
        ]
        lead_ids = odoo_connector.execute('crm.lead', 'search', lead_domain, limit=10)
        leads = []
        if lead_ids:
            leads = odoo_connector.execute('crm.lead', 'read', lead_ids,
                                         fields=['name', 'partner_id', 'email_from', 'phone', 'stage_id', 'create_date', 'description'])
    except Exception as e:
        print(f"Error fetching CRM leads: {e}")
        leads = []

    # Get WhatsApp messages
    try:
        whatsapp_domain = [
            ['message_type', '=', 'comment'],  # Common message type for WhatsApp
            # Add more specific filters if needed based on your WhatsApp integration
        ]
        whatsapp_ids = odoo_connector.execute('mail.message', 'search', whatsapp_domain, limit=10)
        whatsapp_messages = []
        if whatsapp_ids:
            whatsapp_messages = odoo_connector.execute('mail.message', 'read', whatsapp_ids,
                                                     fields=['subject', 'body', 'author_id', 'date', 'subtype_id'])
    except Exception as e:
        print(f"Error fetching WhatsApp messages: {e}")
        whatsapp_messages = []

    return {
        "crm_leads": leads,
        "whatsapp_messages": whatsapp_messages
    }


@app.get("/api/odoo/summary")
async def get_odoo_summary():
    """Return Odoo summary including unpaid invoices, recent activities, and pending tasks."""
    if not odoo_connector or not odoo_connector.uid:
        # Return fallback data when not connected to Odoo
        return {
            "total_unpaid_invoices": 0,
            "recent_activities": [],
            "pending_tasks": [],
            "fallback": True,
            "message": "Using fallback data - not connected to Odoo"
        }

    unpaid_invoices_count = odoo_connector.get_unpaid_invoices_count()
    recent_activities = odoo_connector.get_recent_activities()
    pending_tasks = odoo_connector.get_pending_tasks()

    return {
        "total_unpaid_invoices": unpaid_invoices_count,
        "recent_activities": recent_activities,
        "pending_tasks": pending_tasks,
        "fallback": False
    }


@app.get("/api/whatsapp/list")
async def get_whatsapp_messages():
    """Fetch records from Odoo model mail.message (or specific WhatsApp model)."""
    if not odoo_connector or not odoo_connector.uid:
        raise HTTPException(status_code=500, detail="Not connected to Odoo")

    try:
        # Search for WhatsApp-related messages in mail.message
        # Using a domain that might match WhatsApp messages (adjust as needed)
        domain = [
            ['message_type', '=', 'comment'],  # Common message type
            # Add other filters as needed based on your WhatsApp integration
        ]
        
        message_ids = odoo_connector.execute('mail.message', 'search', domain, limit=50)
        if message_ids:
            messages = odoo_connector.execute('mail.message', 'read', message_ids,
                                           fields=['subject', 'body', 'author_id', 'date', 'subtype_id'])
            return {"messages": messages}
        else:
            return {"messages": []}
    except Exception as e:
        print(f"Error fetching WhatsApp messages: {e}")
        raise HTTPException(status_code=500, detail=f"Error fetching WhatsApp messages: {str(e)}")


@app.get("/api/invoices/list")
async def get_invoices_list():
    """Fetch records from account.move model."""
    if not odoo_connector or not odoo_connector.uid:
        raise HTTPException(status_code=500, detail="Not connected to Odoo")

    try:
        # Search for invoices in account.move
        domain = [
            ['move_type', '=', 'out_invoice']  # Customer invoices
        ]
        
        invoice_ids = odoo_connector.execute('account.move', 'search', domain, limit=50)
        if invoice_ids:
            invoices = odoo_connector.execute('account.move', 'read', invoice_ids,
                                           fields=['name', 'ref', 'partner_id', 'amount_total', 'currency_id', 'invoice_date', 'payment_state'])
            return {"invoices": invoices}
        else:
            return {"invoices": []}
    except Exception as e:
        print(f"Error fetching invoices: {e}")
        raise HTTPException(status_code=500, detail=f"Error fetching invoices: {str(e)}")


@app.post("/api/invoices/update-status")
async def update_invoice_status(request: Request):
    """Update the status of an invoice in Odoo to 'Validated'."""
    if not odoo_connector or not odoo_connector.uid:
        raise HTTPException(status_code=500, detail="Not connected to Odoo")

    try:
        data = await request.json()
        filename = data.get("filename")
        status = data.get("status", "Validated")  # Default to 'Validated'
        
        if not filename:
            raise HTTPException(status_code=400, detail="Filename is required")
        
        # Extract invoice number from filename if possible
        # This assumes invoice filenames follow a pattern like "invoice_20260211_INV001.md"
        import re
        invoice_match = re.search(r'(INV\d+|inv-\d+|invoice-\d+)', filename, re.IGNORECASE)
        
        if invoice_match:
            invoice_number = invoice_match.group(1)
            
            # Search for the specific invoice in Odoo
            domain = [
                ['name', 'ilike', invoice_number]  # Search by invoice number
            ]
            
            invoice_ids = odoo_connector.execute('account.move', 'search', domain)
            
            if invoice_ids:
                # Update the invoice status
                # Note: The exact field for status may vary depending on your Odoo setup
                # Common fields are 'state', 'payment_state', or custom fields
                result = odoo_connector.execute('account.move', 'write', invoice_ids, {
                    'payment_state': status  # Using payment_state as an example
                })
                
                if result:
                    return {
                        "success": True,
                        "message": f"Invoice {invoice_number} status updated to {status}",
                        "invoice_ids": invoice_ids
                    }
                else:
                    return {
                        "success": False,
                        "message": f"Failed to update invoice {invoice_number} status"
                    }
            else:
                return {
                    "success": False,
                    "message": f"Invoice {invoice_number} not found in Odoo"
                }
        else:
            # If we can't extract an invoice number, we'll just return a message
            return {
                "success": False,
                "message": f"Could not identify invoice number in filename: {filename}"
            }
            
    except Exception as e:
        print(f"Error updating invoice status: {e}")
        raise HTTPException(status_code=500, detail=f"Error updating invoice status: {str(e)}")


@app.get("/api/system/health")
async def get_system_health():
    """Return system health including CPU usage, RAM, and AI agent status."""
    # Get CPU usage
    cpu_percent = psutil.cpu_percent(interval=1)
    
    # Get RAM usage
    memory = psutil.virtual_memory()
    ram_percent = memory.percent
    ram_used_gb = round(memory.used / (1024**3), 2)
    ram_total_gb = round(memory.total / (1024**3), 2)
    
    # Check if the main AI agent script is running
    ai_agent_running = False
    try:
        for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                # Handle potential NoneType error for cmdline
                cmdline = proc.info.get('cmdline', [])
                if cmdline:
                    cmdline_str = ' '.join(cmdline)
                    if 'main.py' in cmdline_str and 'python' in cmdline_str.lower():
                        ai_agent_running = True
                        break
            except (psutil.NoSuchProcess, psutil.AccessDenied, AttributeError):
                # Process disappeared or access denied, continue to next
                continue
    except Exception as e:
        print(f"Error checking AI agent status: {e}")
    
    return {
        "cpu_usage_percent": cpu_percent,
        "ram_usage_percent": ram_percent,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "ai_agent_running": ai_agent_running,
        "timestamp": datetime.now().isoformat()
    }


@app.get("/stats")
async def get_stats():
    """Return statistics for the dashboard including active tasks, vault files, CPU/RAM usage, and chart data."""
    # Get system stats
    cpu_percent = psutil.cpu_percent(interval=1)
    memory = psutil.virtual_memory()
    ram_percent = memory.percent

    # Get vault files count
    vault_files_count = 0
    for folder_name in FOLDERS_TO_WATCH:
        folder_path = VAULT_PATH / folder_name
        if folder_path.exists():
            vault_files_count += len([f for f in folder_path.iterdir() if f.is_file()])

    # For active tasks, we'll use the pending tasks from Odoo if available
    active_tasks_count = 0
    if odoo_connector and odoo_connector.uid:
        try:
            pending_tasks = odoo_connector.get_pending_tasks()
            active_tasks_count = len(pending_tasks) if pending_tasks else 0
        except:
            active_tasks_count = 0

    # Sample chart data - in a real implementation, this would come from actual metrics
    chart_data = [
        {"time": "09:00", "cpu": 20, "ram": 30},
        {"time": "10:00", "cpu": 25, "ram": 35},
        {"time": "11:00", "cpu": 40, "ram": 45},
        {"time": "12:00", "cpu": 35, "ram": 40},
        {"time": "13:00", "cpu": 50, "ram": 55},
        {"time": "14:00", "cpu": 45, "ram": 50},
        {"time": "15:00", "cpu": 60, "ram": 65},
    ]

    return {
        "active_tasks": active_tasks_count,
        "vault_files": vault_files_count,
        "cpu_usage": cpu_percent,
        "ram_usage": ram_percent,
        "chart_data": chart_data
    }


@app.get("/api/accounting/summary")
async def get_accounting_summary():
    """Return accounting summary including revenue, expenses, and net income."""
    # For now, returning mock data - in a real implementation, this would connect to accounting systems
    return {
        "revenue": 12500,
        "expenses": 8750,
        "net": 3750
    }


@app.get("/api/logs/terminal")
async def get_terminal_logs():
    """Return the last 20 lines of the orchestrator log."""
    log_file = VAULT_PATH / "Logs" / "orchestrator.log"
    
    if not log_file.exists():
        return {"lines": []}
    
    try:
        with open(log_file, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        
        # Return the last 20 lines
        last_lines = lines[-20:] if len(lines) >= 20 else lines
        return {"lines": [line.strip() for line in last_lines]}
    except Exception as e:
        print(f"Error reading log file: {e}")
        return {"lines": []}


from pydantic import BaseModel

class ChatRequest(BaseModel):
    message: str

@app.post("/api/chat")
async def chat(request: ChatRequest):
    """Handle chat messages and provide responses based on system data with enhanced business context."""
    message = request.message
    
    # Gather comprehensive business context to include in the response
    # Get vault summary
    vault_summary = {}
    total_vault_files = 0
    for folder_name in FOLDERS_TO_WATCH:
        folder_path = VAULT_PATH / folder_name
        if folder_path.exists():
            files_in_folder = [f for f in folder_path.iterdir() if f.is_file()]
            vault_summary[folder_name] = len(files_in_folder)
            total_vault_files += len(files_in_folder)

    # Get system stats
    cpu_percent = psutil.cpu_percent(interval=1)
    memory = psutil.virtual_memory()
    ram_percent = memory.percent
    ram_used_gb = round(memory.used / (1024**3), 2)
    ram_total_gb = round(memory.total / (1024**3), 2)

    # Get active tasks
    active_tasks_count = 0
    if odoo_connector and odoo_connector.uid:
        try:
            pending_tasks = odoo_connector.get_pending_tasks()
            active_tasks_count = len(pending_tasks) if pending_tasks else 0
        except:
            active_tasks_count = 0

    # Get Odoo business stats
    unpaid_invoices_count = 0
    whatsapp_messages_count = 0
    recent_activities = []
    pending_odoo_tasks = []
    if odoo_connector and odoo_connector.uid:
        try:
            unpaid_invoices_count = odoo_connector.get_unpaid_invoices_count()
            recent_activities = odoo_connector.get_recent_activities(limit=5)
            pending_odoo_tasks = odoo_connector.get_pending_tasks(limit=5)
            
            # Get WhatsApp messages count
            whatsapp_domain = [
                ['message_type', '=', 'comment'],  # Common message type for WhatsApp
            ]
            whatsapp_message_ids = odoo_connector.execute('mail.message', 'search', whatsapp_domain, limit=50)
            whatsapp_messages_count = len(whatsapp_message_ids) if whatsapp_message_ids else 0
        except:
            pass  # Use defaults if Odoo is not available

    # Create System Prompt for the AI with business context
    system_prompt = f"""You are an AI Business Assistant. Here is the current business context:

Pending Invoices: {unpaid_invoices_count}
WhatsApp Messages: {whatsapp_messages_count}
Vault Status: Total {total_vault_files} files across categories: {vault_summary}

Please use this data to answer the user's questions."""
    
    # Convert message to lowercase for easier matching
    lower_msg = message.lower()

    # Check if the message is asking about vault data
    if any(keyword in lower_msg for keyword in ["vault", "file", "document", "need action", "approved", "in progress", "done"]):
        # Fetch detailed vault data
        files = []
        for folder_name in FOLDERS_TO_WATCH:
            folder_path = VAULT_PATH / folder_name
            if folder_path.exists():
                for file_path in folder_path.iterdir():
                    if file_path.is_file():
                        files.append(get_file_info(file_path))

        # Count files by category
        category_counts = {}
        for file in files:
            category = file['category']
            category_counts[category] = category_counts.get(category, 0) + 1

        response = f"I found {len(files)} total files in the vault system. Here's the breakdown by category: "
        for category, count in category_counts.items():
            response += f"{category.replace('_', ' ').title()}: {count}, "
        response = response.rstrip(", ") + "."

        return {"response": response}

    # Check if the message is asking about system stats
    elif any(keyword in lower_msg for keyword in ["system", "stats", "cpu", "ram", "usage", "resources", "performance"]):
        response = f"Current system stats: CPU usage is {cpu_percent}%, RAM usage is {ram_percent}% ({ram_used_gb}GB/{ram_total_gb}GB). "
        response += f"There are {total_vault_files} files in the vault and {active_tasks_count} active tasks."

        return {"response": response}

    # Check if the message is asking about invoices
    elif any(keyword in lower_msg for keyword in ["invoice", "invoices", "billing", "bill", "payment"]):
        if odoo_connector and odoo_connector.uid:
            try:
                unpaid_invoices_count = odoo_connector.get_unpaid_invoices_count()
                response = f"Currently there are {unpaid_invoices_count} unpaid invoices in the system."
                
                # Get more details about invoices
                domain = [['move_type', '=', 'out_invoice']]
                invoice_ids = odoo_connector.execute('account.move', 'search', domain, limit=5)
                if invoice_ids:
                    invoices = odoo_connector.execute('account.move', 'read', invoice_ids,
                                                   fields=['name', 'partner_id', 'amount_total', 'invoice_date', 'payment_state'])
                    response += f" Here are some recent invoices: "
                    for inv in invoices[:3]:  # Show first 3
                        partner_name = inv.get('partner_id', [None, 'Unknown'])[1] if isinstance(inv.get('partner_id'), list) else inv.get('partner_id', 'Unknown')
                        response += f"Invoice {inv.get('name', 'N/A')} for {partner_name} of amount {inv.get('amount_total', 'N/A')} ({inv.get('payment_state', 'N/A')}), "
                    response = response.rstrip(", ") + "."
                
                return {"response": response}
            except Exception as e:
                return {"response": f"Error retrieving invoice information: {str(e)}"}
        else:
            return {"response": "Unable to connect to Odoo for invoice information."}

    # Check if the message is asking about activities or tasks
    elif any(keyword in lower_msg for keyword in ["activity", "task", "activities", "pending", "todo"]):
        if odoo_connector and odoo_connector.uid:
            try:
                pending_tasks = odoo_connector.get_pending_tasks(limit=10)
                response = f"You have {len(pending_tasks)} pending tasks. "
                
                if pending_tasks:
                    response += "Here are some upcoming tasks: "
                    for task in pending_tasks[:3]:  # Show first 3
                        task_type = task.get('activity_type_id', [None, 'Unknown'])[1] if isinstance(task.get('activity_type_id'), list) else task.get('activity_type_id', 'Unknown')
                        res_name = task.get('res_name', 'Unknown')
                        deadline = task.get('date_deadline', 'No deadline')
                        response += f"{task_type} for {res_name} (due: {deadline}), "
                    response = response.rstrip(", ") + "."
                
                return {"response": response}
            except Exception as e:
                return {"response": f"Error retrieving task information: {str(e)}"}
        else:
            return {"response": "Unable to connect to Odoo for task information."}

    # Check if the message is asking about WhatsApp
    elif any(keyword in lower_msg for keyword in ["whatsapp", "whats app", "message", "messages"]):
        if odoo_connector and odoo_connector.uid:
            try:
                # Get WhatsApp messages
                whatsapp_domain = [
                    ['message_type', '=', 'comment'],  # Adjust as needed for your WhatsApp integration
                ]
                whatsapp_message_ids = odoo_connector.execute('mail.message', 'search', whatsapp_domain, limit=10)
                if whatsapp_message_ids:
                    whatsapp_messages = odoo_connector.execute('mail.message', 'read', whatsapp_message_ids,
                                                           fields=['subject', 'body', 'author_id', 'date'])
                    response = f"There are {len(whatsapp_message_ids)} WhatsApp messages. "
                    
                    if whatsapp_messages:
                        response += "Recent messages: "
                        for msg in whatsapp_messages[:3]:  # Show first 3
                            author = msg.get('author_id', [None, 'Unknown'])[1] if isinstance(msg.get('author_id'), list) else msg.get('author_id', 'Unknown')
                            response += f"From {author}: {msg.get('subject', 'No subject')[:50]}..., "
                        response = response.rstrip(", ") + "."
                    
                    return {"response": response}
                else:
                    return {"response": "There are currently no WhatsApp messages in the system."}
            except Exception as e:
                return {"response": f"Error retrieving WhatsApp information: {str(e)}"}
        else:
            return {"response": "Unable to connect to Odoo for WhatsApp information."}

    # Default response for other queries - include comprehensive business context
    else:
        # For general queries, include the system prompt in the response
        response = f"{system_prompt}\n\nBased on your message '{message}', I can provide detailed information about vault files, system stats, invoices, or tasks. Ask me specific questions about any of these areas!"
        
        return {"response": response}


# Global storage for LinkedIn posts
linkedin_posts = []

@app.get("/api/gmail/list")
async def get_gmail_emails():
    """Fetch latest emails from Gmail (placeholder implementation)."""
    # Placeholder implementation - in a real scenario, this would connect to Gmail API
    # For now, return mock data to simulate the integration
    try:
        # This would be replaced with actual Gmail API integration
        # from googleapiclient.discovery import build
        # service = build('gmail', 'v1', credentials=creds)
        # messages = service.users().messages().list(userId='me').execute()
        
        # Mock data for demonstration
        emails = [
            {
                "id": "1",
                "subject": "Project Update: Q1 Goals",
                "sender": "client@example.com",
                "snippet": "Just wanted to share the latest updates on our Q1 goals...",
                "timestamp": "2026-02-10T09:30:00Z",
                "unread": True
            },
            {
                "id": "2", 
                "subject": "Meeting Tomorrow at 10am",
                "sender": "team@company.com",
                "snippet": "Don't forget about our team meeting tomorrow morning...",
                "timestamp": "2026-02-09T16:45:00Z",
                "unread": False
            }
        ]
        return {"emails": emails}
    except Exception as e:
        print(f"Error fetching Gmail emails: {e}")
        return {"emails": []}


@app.post("/api/social/generate-post")
async def generate_linkedin_post(topic: str):
    """Generate a LinkedIn post based on a topic using AI."""
    # In a real implementation, this would call an AI service
    # For now, we'll simulate the generation with mock data
    import random
    
    # Mock AI-generated content based on the topic
    sample_openings = [
        f"Exciting developments in {topic} are reshaping our industry...",
        f"Thought-provoking insights on {topic} that every professional should know...",
        f"The future of {topic} is more promising than ever...",
        f"What if I told you that {topic} is revolutionizing business practices?",
        f"Key trends in {topic} that will define the coming year..."
    ]
    
    sample_body = [
        f"As we navigate the evolving landscape of {topic}, it's crucial to stay ahead of emerging trends. Industry leaders are recognizing the importance of innovation and adaptation to drive success.",
        f"Recent developments in {topic} have highlighted the need for strategic thinking and collaborative approaches. Organizations that embrace change are positioning themselves for sustainable growth.",
        f"The intersection of technology and {topic} presents unprecedented opportunities for businesses willing to innovate. Forward-thinking companies are already leveraging these advancements to gain competitive advantages."
    ]
    
    sample_closing = [
        f"What are your thoughts on the future of {topic}? Share your insights in the comments below.",
        f"How is your organization approaching {topic}? I'd love to hear about your experiences.",
        f"Stay tuned for more insights on {topic} as we continue to explore this dynamic field."
    ]
    
    content = f"{random.choice(sample_openings)}\n\n{random.choice(sample_body)}\n\n{random.choice(sample_closing)}"
    
    # Generate a mock image URL (in a real implementation, this would generate an actual image)
    image_url = f"https://placehold.co/600x315/e2e8f0/64748b?text=LinkedIn+Post+Image+for+{topic.replace(' ', '+')}"
    
    # Create a new post and add to global storage
    new_post = {
        "id": f"post_{int(datetime.now().timestamp())}",
        "topic": topic,
        "content": content,
        "image_url": image_url,
        "status": "draft",
        "created_at": datetime.now().isoformat()
    }
    
    linkedin_posts.append(new_post)
    
    return new_post


@app.post("/api/social/post-linkedin")
async def post_to_linkedin(request: Request):
    """Post content to LinkedIn (mock implementation)."""
    # Parse the request body
    try:
        body = await request.json()
        content = body.get('content', '')
        image_url = body.get('imageUrl', '') or body.get('image_url', '')
    except:
        # Fallback to form data if JSON fails
        form_data = await request.form()
        content = form_data.get('content', '')
        image_url = form_data.get('image_url', '') or form_data.get('imageUrl', '')

    # In a real implementation, this would call the LinkedIn API
    # For now, we'll simulate the posting with a mock response
    
    # Here's where you would integrate with the LinkedIn API
    # Example: https://docs.microsoft.com/en-us/linkedin/marketing/integrations/community-management/shares/ugc-posts-api
    # You would need LinkedIn OAuth tokens and follow their API specifications
    
    # Mock response simulating a successful LinkedIn post
    post_result = {
        "success": True,
        "message": "Post successfully published to LinkedIn",
        "post_id": f"post_{int(datetime.now().timestamp())}",
        "timestamp": datetime.now().isoformat()
    }
    
    # Update the post status in the global storage
    for post in linkedin_posts:
        if post['content'] == content and post['image_url'] == image_url:
            post['status'] = 'posted'
            post['posted_at'] = datetime.now().isoformat()
            break
    
    return post_result


@app.post("/api/social/post-twitter")
async def post_to_twitter(request: Request):
    """Post content to Twitter/X (mock implementation)."""
    # Parse the request body
    try:
        body = await request.json()
        content = body.get('content', '')
        image_url = body.get('imageUrl', '') or body.get('image_url', '')
    except:
        # Fallback to form data if JSON fails
        form_data = await request.form()
        content = form_data.get('content', '')
        image_url = form_data.get('image_url', '') or form_data.get('imageUrl', '')

    # In a real implementation, this would call the Twitter API v2
    # For now, we'll simulate the posting with a mock response

    # Here's where you would integrate with the Twitter API
    # Example: https://developer.twitter.com/en/docs/twitter-api
    # You would need Twitter API credentials and follow their API specifications

    # Mock response simulating a successful Twitter post
    post_result = {
        "success": True,
        "message": "Post successfully published to Twitter",
        "post_id": f"tweet_{int(datetime.now().timestamp())}",
        "timestamp": datetime.now().isoformat()
    }

    return post_result


@app.post("/api/social/post-facebook")
async def post_to_facebook(request: Request):
    """Post content to Facebook (mock implementation)."""
    # Parse the request body
    try:
        body = await request.json()
        content = body.get('content', '')
        image_url = body.get('imageUrl', '') or body.get('image_url', '')
    except:
        # Fallback to form data if JSON fails
        form_data = await request.form()
        content = form_data.get('content', '')
        image_url = form_data.get('image_url', '') or form_data.get('imageUrl', '')

    # In a real implementation, this would call the Facebook Graph API
    # For now, we'll simulate the posting with a mock response

    # Here's where you would integrate with the Facebook Graph API
    # Example: https://developers.facebook.com/docs/graph-api
    # You would need Facebook Page access token and follow their API specifications

    # Mock response simulating a successful Facebook post
    post_result = {
        "success": True,
        "message": "Post successfully published to Facebook",
        "post_id": f"fb_{int(datetime.now().timestamp())}",
        "timestamp": datetime.now().isoformat()
    }

    return post_result


@app.get("/api/social/posts")
async def get_linkedin_posts():
    """Get all LinkedIn posts."""
    return {"posts": linkedin_posts}


@app.get("/api/social/posts/history")
async def get_linkedin_post_history():
    """Get posted LinkedIn posts history."""
    # Return only posts that have been published
    posted = [post for post in linkedin_posts if post['status'] == 'posted']
    return {"posts": posted}


@app.get("/api/system/stats")
async def get_system_stats():
    """Get system stats including Odoo data and WhatsApp messages."""
    # Check if Odoo is connected
    if not odoo_connector or not odoo_connector.uid:
        # Return fallback data when not connected to Odoo
        return {
            "active_tasks": 0,
            "odoo_revenue": 0,
            "crm_leads": 0,
            "whatsapp_leads": 0,
            "fallback": True,
            "message": "Using fallback data - not connected to Odoo"
        }
    
    # Connect to Odoo to get posted invoices and CRM leads
    odoo_active_tasks = 0
    odoo_revenue = 0
    crm_leads_count = 0
    
    if odoo_connector and odoo_connector.uid:
        try:
            # Get count of posted invoices
            invoice_domain = [
                ['move_type', '=', 'out_invoice'],
                ['state', '=', 'posted']
            ]
            invoice_ids = odoo_connector.execute('account.move', 'search', invoice_domain)
            if invoice_ids:
                invoices = odoo_connector.execute('account.move', 'read', invoice_ids,
                                               fields=['amount_total'])
                odoo_revenue = sum(inv.get('amount_total', 0) for inv in invoices)
                odoo_active_tasks = len(invoice_ids)
            
            # Get count of CRM leads
            lead_domain = [
                ['type', '=', 'lead']
            ]
            lead_ids = odoo_connector.execute('crm.lead', 'search', lead_domain)
            crm_leads_count = len(lead_ids) if lead_ids else 0
        except Exception as e:
            print(f"Error fetching Odoo data: {e}")
    
    # Query WhatsApp connector logs to count total messages today
    # Since we don't have direct access to the Flask app logs from here,
    # we'll fetch WhatsApp messages from Odoo as a proxy
    whatsapp_leads = 0
    try:
        whatsapp_domain = [
            ['message_type', '=', 'comment']
        ]
        whatsapp_ids = odoo_connector.execute('mail.message', 'search', whatsapp_domain)
        whatsapp_leads = len(whatsapp_ids) if whatsapp_ids else 0
    except Exception as e:
        print(f"Error fetching WhatsApp data: {e}")
    
    return {
        "active_tasks": odoo_active_tasks,
        "odoo_revenue": odoo_revenue,
        "crm_leads": crm_leads_count,
        "whatsapp_leads": whatsapp_leads,
        "fallback": False
    }


@app.get("/api/taskMerged")
async def get_merged_tasks():
    """Return merged tasks combining data from Odoo and system stats."""
    # Get Odoo tasks if available
    odoo_tasks = []
    if odoo_connector and odoo_connector.uid:
        try:
            # Get pending tasks from Odoo
            pending_tasks = odoo_connector.get_pending_tasks(limit=20)
            
            # Format Odoo tasks to match expected structure
            for idx, task in enumerate(pending_tasks):
                activity_type = task.get('activity_type_id', [None, 'Generic Task'])[1] if isinstance(task.get('activity_type_id'), list) else task.get('activity_type_id', 'Generic Task')
                
                odoo_tasks.append({
                    "id": idx + 1,
                    "title": task.get('summary', f"Odoo Task {idx + 1}"),
                    "description": task.get('res_name', ''),
                    "status": task.get('state', 'pending'),
                    "source": "odoo",
                    "priority": "medium",  # Default priority
                    "dueDate": task.get('date_deadline', ''),
                    "assignee": "AI Employee",
                    "activityType": activity_type,
                    "createdAt": task.get('create_date', datetime.now().isoformat())
                })
        except Exception as e:
            print(f"Error fetching Odoo tasks: {e}")
    
    # Get system tasks (from vault files, etc.)
    system_tasks = []
    for folder_name in FOLDERS_TO_WATCH:
        folder_path = VAULT_PATH / folder_name
        if folder_path.exists():
            for file_path in folder_path.iterdir():
                if file_path.is_file():
                    stat = file_path.stat()
                    system_tasks.append({
                        "id": len(odoo_tasks) + len(system_tasks) + 1,
                        "title": file_path.name,
                        "description": f"File in {folder_name} folder",
                        "status": folder_name.lower().replace("_", "-"),  # e.g., "needs-action", "in-progress"
                        "source": "system",
                        "priority": "medium",  # Default priority
                        "dueDate": "",  # No due date for system tasks
                        "assignee": "AI Employee",
                        "activityType": "file-processing",
                        "createdAt": datetime.fromtimestamp(stat.st_mtime).isoformat()
                    })
    
    # Combine both sets of tasks
    all_tasks = odoo_tasks + system_tasks
    
    # Sort by creation date (newest first)
    all_tasks.sort(key=lambda x: x['createdAt'], reverse=True)
    
    return {"data": all_tasks}


@app.get("/api/system/intelligence-logs")
async def get_system_intelligence_logs():
    """Get system intelligence logs for autonomous actions taken by AI."""
    global system_intelligence_logs
    return {"logs": system_intelligence_logs}


@app.get("/api/vault/file-summary")
async def get_vault_file_summary(filepath: str):
    """Get AI-generated summary of a vault file."""
    # Verify the file is in the vault directory to prevent path traversal
    vault_path = Path(VAULT_PATH)
    requested_path = Path(filepath)
    
    # Resolve the path to make sure it's within the vault directory
    try:
        resolved_path = requested_path.resolve()
        if not str(resolved_path).startswith(str(vault_path)):
            raise HTTPException(status_code=400, detail="File path is not within vault directory")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid file path")
    
    summary = await get_file_summary(str(resolved_path))
    return {"summary": summary}


@app.get("/api/gmail/unread")
async def get_unread_emails(count: int = 10):
    """Get unread emails from Gmail."""
    try:
        # Import the Gmail manager
        from skills.gmail_manager import get_unread_emails
        emails = get_unread_emails(count)
        return {"emails": emails}
    except Exception as e:
        print(f"Error fetching unread emails: {e}")
        raise HTTPException(status_code=500, detail=f"Error fetching emails: {str(e)}")


@app.post("/api/gmail/draft-reply")
async def draft_email_reply(request: Request):
    """Draft a reply to an email based on its content."""
    try:
        data = await request.json()
        subject = data.get("subject", "")
        body = data.get("body", "")
        sender = data.get("sender", "")
        
        # Import the Gmail manager
        from skills.gmail_manager import draft_reply_to_email
        reply = draft_reply_to_email(subject, body, sender)
        
        return {"reply": reply}
    except Exception as e:
        print(f"Error drafting email reply: {e}")
        raise HTTPException(status_code=500, detail=f"Error drafting reply: {str(e)}")


@app.post("/api/gmail/send-reply")
async def send_email_reply(request: Request):
    """Send a reply to an email."""
    try:
        data = await request.json()
        email_id = data.get("email_id")
        reply_body = data.get("reply_body")
        
        if not email_id or not reply_body:
            raise HTTPException(status_code=400, detail="Email ID and reply body are required")
        
        # Import the Gmail manager
        from skills.gmail_manager import send_reply_to_email
        success = send_reply_to_email(email_id, reply_body)
        
        if success:
            return {"success": True, "message": "Email reply sent successfully"}
        else:
            return {"success": False, "message": "Failed to send email reply"}
    except Exception as e:
        print(f"Error sending email reply: {e}")
        raise HTTPException(status_code=500, detail=f"Error sending reply: {str(e)}")


@app.post("/api/gmail/mark-read")
async def mark_email_read(request: Request):
    """Mark an email as read."""
    try:
        data = await request.json()
        email_id = data.get("email_id")
        
        if not email_id:
            raise HTTPException(status_code=400, detail="Email ID is required")
        
        # Import the Gmail manager
        from skills.gmail_manager import mark_email_as_read
        success = mark_email_as_read(email_id)
        
        if success:
            return {"success": True, "message": "Email marked as read successfully"}
        else:
            return {"success": False, "message": "Failed to mark email as read"}
    except Exception as e:
        print(f"Error marking email as read: {e}")
        raise HTTPException(status_code=500, detail=f"Error marking email as read: {str(e)}")


@app.post("/api/demo/trigger-all")
async def trigger_demo_cycle():
    """Simulate a full demo cycle with WhatsApp message, invoice creation, and email."""
    global system_intelligence_logs
    
    try:
        # Add a mock WhatsApp message to the system intelligence logs
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "action": "AI Agent: WhatsApp Order Detected",
            "details": "Detected new order from WhatsApp. Drafted Invoice #882 in Odoo."
        }
        system_intelligence_logs.append(log_entry)
        
        # Keep only the last 50 logs
        if len(system_intelligence_logs) > 50:
            system_intelligence_logs.pop(0)
        
        # Simulate creating a draft invoice in Odoo
        # In a real implementation, this would call the Odoo API to create an invoice
        # For demo purposes, we'll just log the action
        
        # Create a mock email for the Smart Inbox
        mock_email = {
            "id": f"demo_{int(datetime.now().timestamp())}",
            "subject": "Regarding the AI Project - Can we start Monday?",
            "sender": "client@example.com",
            "date": datetime.now().isoformat(),
            "body": "Hi, I wanted to follow up on our AI project. Can we start implementation on Monday?",
            "snippet": "Hi, I wanted to follow up on our AI project. Can we start implementation on Monday?"
        }
        
        # In a real implementation, we would store this in a database or cache
        # For the frontend to pick up, we'll return it in the response
        # The frontend would handle adding it to the email list
        
        return {
            "success": True,
            "message": "Demo cycle triggered successfully",
            "actions": [
                "Added mock WhatsApp message",
                "Created mock Draft Invoice #882",
                "Added System Intelligence Log entry",
                "Added mock Unread Email to Smart Inbox"
            ],
            "mock_email": mock_email
        }
    except Exception as e:
        print(f"Error triggering demo cycle: {e}")
        raise HTTPException(status_code=500, detail=f"Error triggering demo: {str(e)}")


@app.get("/")
async def root():
    """Root endpoint to confirm API is running."""
    return {
        "message": "Headless FastAPI Backend for AI Employee",
        "status": "running",
        "endpoints": [
            "/api/vault/list",
            "/api/vault/move",
            "/api/vault/delete",
            "/api/generate/draft",
            "/api/odoo/summary",
            "/api/whatsapp/list",
            "/api/invoices/list",
            "/api/system/health",
            "/api/system/stats",
            "/api/system/intelligence-logs",
            "/api/vault/file-summary",
            "/api/gmail/unread",
            "/api/gmail/draft-reply",
            "/api/gmail/send-reply",
            "/api/gmail/mark-read",
            "/api/demo/trigger-all",
            "/api/chat",
            "/api/social/generate-post",
            "/api/social/post-linkedin",
            "/api/social/post-twitter",
            "/api/social/post-facebook",
            "/api/taskMerged"
        ]
    }