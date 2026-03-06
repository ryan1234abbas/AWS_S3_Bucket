# LocalCloud v2 – Mock AWS S3

![Python Version](https://img.shields.io/badge/python-3.11-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A lightweight **local cloud storage solution** that mimics AWS S3 functionality.  
Upload, tag, preview, and share files with **AI-powered tagging** and presigned-like URLs — all running locally.

---

## 🚀 Features

- **Create and manage buckets** like S3.  
- **Upload files** via drag & drop or file picker.  
- **AI-generated tags** for images and text files using Anthropic Claude API.  
- **Preview files** directly in the browser: images, text, PDF, audio, video.  
- **Generate presigned-style links** to share files securely.  
- **Search files** across buckets by name or tags.  
- **Event log** tracks all actions in real time.  
- **Responsive web UI** with modern dark theme.  

---

## 🛠 Tech Stack

- **Backend:** Python 3, HTTPServer  
- **Frontend:** HTML, CSS, JavaScript  
- **AI Tagging:** Claude (Anthropic API)  
- **Storage:** Local filesystem (`localcloud-storage/`)  

---

## ⚡ Installation

1. **Clone the repo:**
```bash
git clone https://github.com/ryan1234abbas/AWS_S3_Bucket.git
cd AWS_S3_Bucket

python3 -m venv venv
source venv/bin/activate  # macOS/Linux
# Windows: venv\Scripts\activate

pip install -r requirements.txt
export ANTHROPIC_API_KEY="your_api_key_here"
python app.py
