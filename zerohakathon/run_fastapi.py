import subprocess
import sys
import os

def install_requirements():
    """Install required packages from requirements.txt"""
    print("Installing requirements...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"])
    print("Requirements installed successfully!")

def run_server():
    """Run the FastAPI server"""
    print("Starting FastAPI server on http://127.0.0.1:8000")
    subprocess.check_call([
        sys.executable, "-m", "uvicorn", 
        "main_fastapi:app", 
        "--host", "127.0.0.1", 
        "--port", "8000",
        "--reload"  # Enable auto-reload for development
    ])

if __name__ == "__main__":
    # Install requirements if not already installed
    install_requirements()
    
    # Run the server
    run_server()