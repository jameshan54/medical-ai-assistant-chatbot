import requests
from config import API_URL


def upload_pdfs_api(files):
    files_payload = [("files", (f.name, f.read(), "application/pdf")) for f in files]
    return requests.post(f"{API_URL}/upload_pdfs/", files=files_payload)


def ask_question(question, participant_code="P001", conversation_id=None):
    data = {
        "question": question,
        "participant_code": participant_code,
    }
    if conversation_id:
        data["conversation_id"] = conversation_id
    return requests.post(f"{API_URL}/ask/", data=data)


def create_conversation_api(participant_code="P001"):
    return requests.post(
        f"{API_URL}/conversations/",
        params={"participant_code": participant_code},
    )


def get_conversation_api(conversation_id, participant_code="P001"):
    return requests.get(
        f"{API_URL}/conversations/{conversation_id}",
        params={"participant_code": participant_code},
    )


def delete_conversation_api(conversation_id, participant_code="P001"):
    return requests.delete(
        f"{API_URL}/conversations/{conversation_id}",
        params={"participant_code": participant_code},
    )


def upload_csv_api(file, participant_code="P001"):
    return requests.post(
        f"{API_URL}/upload_csv/",
        files={"file": (file.name, file.read(), "text/csv")},
        data={"participant_code": participant_code},
    )
