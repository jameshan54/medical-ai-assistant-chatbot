import streamlit as st
from utils.api import ask_question, delete_conversation_api


def render_chat():
    st.subheader("💬 Chat with your assistant")

    code = st.session_state.get("participant_code", "P001")
    st.caption(f"Query target: **{code}**")

    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "conversation_id" not in st.session_state:
        st.session_state.conversation_id = None

    cols = st.columns([3, 1])
    with cols[0]:
        cid = st.session_state.conversation_id
        st.caption(
            f"Conversation: `{cid}`" if cid else "Conversation: _(new on first message)_"
        )
    with cols[1]:
        if st.button("New chat", use_container_width=True):
            old = st.session_state.conversation_id
            if old:
                try:
                    delete_conversation_api(old, participant_code=code)
                except Exception:
                    pass
            st.session_state.conversation_id = None
            st.session_state.messages = []
            st.rerun()

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            tools_used = msg.get("tools_used", [])
            if tools_used:
                st.caption(f"Tools: {', '.join(tools_used)}")

    user_input = st.chat_input("Type your question....")
    if user_input:
        st.chat_message("user").markdown(user_input)
        st.session_state.messages.append({"role": "user", "content": user_input})

        response = ask_question(
            user_input,
            participant_code=code,
            conversation_id=st.session_state.conversation_id,
        )

        if response.status_code == 200:
            data = response.json()
            answer = data["response"]
            tools_used = data.get("tools_used", [])
            if data.get("conversation_id"):
                st.session_state.conversation_id = data["conversation_id"]
            with st.chat_message("assistant"):
                st.markdown(answer)
                if tools_used:
                    st.caption(f"Tools: {', '.join(tools_used)}")
            st.session_state.messages.append({
                "role": "assistant",
                "content": answer,
                "tools_used": tools_used,
            })
        else:
            st.error(f"Error: {response.text}")
