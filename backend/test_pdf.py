import requests

url = "http://127.0.0.1:8000/extract-pdfs"

pdf_path = r"C:\Users\Rohan\Downloads\DBMS_Predicted_Question_Paper.pdf"

with open(pdf_path, "rb") as pdf:
    response = requests.post(
        url,
        data={"subject": "DBMS"},
        files=[("files", ("DBMS.pdf", pdf, "application/pdf"))]
    )

print("Status:", response.status_code)
data = response.json()
print("Subject:", data.get("subject"))
print("Total files:", data.get("total_files"))
print("Total pages:", data.get("total_pages"))
print("Message:", data.get("message"))
if data.get("files"):
    for f in data["files"]:
        print(f"  - {f['filename']}: {f['pages']} pages, has_text={f['has_text']}, chars={f['char_count']}")
        print(f"    Preview: {f['text'][:100]}...")
