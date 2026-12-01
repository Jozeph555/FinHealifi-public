import { useState } from "react";
import api from "../services/api";
import { advisorErrorText, advisorPayload } from "../utils/advisor";

// Стан розмови з радником: повідомлення, підказані запитання, поле вводу,
// очікування відповіді й помилка. askQuestion надсилає запитання в
// POST /advisor/answer і додає відповідь та запитання follow_up.
export default function useAdvisorChat() {
  const [messages, setMessages] = useState([]); // {role: 'user'|'assistant'|'static', text}
  const [suggestions, setSuggestions] = useState([]);
  const [input, setInput] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState(null);

  async function askQuestion(question) {
    if (!question.trim() || isSending) return;
    setError(null);
    setMessages((prev) => [...prev, { role: "user", text: question }]);
    setSuggestions([]);
    setInput("");
    setIsSending(true);
    try {
      const res = await api.post("/advisor/answer", advisorPayload(question));
      setMessages((prev) => [...prev, { role: "assistant", text: res.data.answer }]);
      setSuggestions(res.data.follow_up || []);
    } catch (err) {
      setError(advisorErrorText(err));
    } finally {
      setIsSending(false);
    }
  }

  return { messages, setMessages, suggestions, setSuggestions, input, setInput, isSending, error, setError, askQuestion };
}
