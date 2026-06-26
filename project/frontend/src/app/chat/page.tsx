"use client";

import { useState, useRef, useEffect } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import api from "@/lib/api";

interface Message {
  role: "user" | "assistant";
  content: string;
  timestamp?: string;
  model?: string;
}

interface ChatSession {
  id: string;
  title: string;
  messages: Message[];
  createdAt: string;
}

function generateId() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
}

export default function ChatPage() {
  const [sessions, setSessions] = useState<ChatSession[]>(() => {
    if (typeof window !== "undefined") {
      const saved = localStorage.getItem("chat_sessions");
      return saved ? JSON.parse(saved) : [];
    }
    return [];
  });
  const [activeSessionId, setActiveSessionId] = useState<string>(() => {
    if (typeof window !== "undefined") {
      return localStorage.getItem("chat_active_session") || "";
    }
    return "";
  });
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);

  const activeSession = sessions.find((s) => s.id === activeSessionId);
  const messages = activeSession?.messages || [];

  // Persist
  useEffect(() => {
    if (typeof window !== "undefined") {
      localStorage.setItem("chat_sessions", JSON.stringify(sessions));
    }
  }, [sessions]);

  useEffect(() => {
    if (typeof window !== "undefined") {
      localStorage.setItem("chat_active_session", activeSessionId);
    }
  }, [activeSessionId]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const createNewSession = () => {
    const newSession: ChatSession = {
      id: generateId(),
      title: "New Chat",
      messages: [],
      createdAt: new Date().toISOString(),
    };
    setSessions([newSession, ...sessions]);
    setActiveSessionId(newSession.id);
  };

  const deleteSession = (id: string) => {
    const updated = sessions.filter((s) => s.id !== id);
    setSessions(updated);
    if (activeSessionId === id) {
      setActiveSessionId(updated[0]?.id || "");
    }
  };

  const updateSessionMessages = (newMessages: Message[]) => {
    setSessions(sessions.map((s) =>
      s.id === activeSessionId
        ? { ...s, messages: newMessages, title: s.title === "New Chat" && newMessages[0] ? newMessages[0].content.slice(0, 20) : s.title }
        : s
    ));
  };

  const sendMessage = async () => {
    if (!input.trim() || loading || !activeSessionId) return;

    const controller = new AbortController();
    abortControllerRef.current = controller;

    const userMessage: Message = {
      role: "user",
      content: input.trim(),
      timestamp: new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }),
    };
    const newMessages = [...messages, userMessage];
    updateSessionMessages(newMessages);
    setInput("");
    setLoading(true);

    try {
      const historyToSend = newMessages.slice(-20).map((m) => ({
        role: m.role,
        content: m.content,
      }));

      const response = await api.post("/api/chat/completions", {
        messages: historyToSend,
      }, {
        timeout: 180000,
        signal: controller.signal,
      });

      const content = response.data.content || response.data.error || "No response";
      const assistantMessage: Message = {
        role: "assistant",
        content,
        timestamp: new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }),
        model: response.data.model,
      };
      updateSessionMessages([...newMessages, assistantMessage]);
    } catch (error: unknown) {
      const err = error as { code?: string; name?: string; response?: { data?: { detail?: string } }; message?: string };
      const canceled = controller.signal.aborted || err.code === "ERR_CANCELED" || err.name === "CanceledError";
      if (canceled) {
        updateSessionMessages(messages);
        setInput(userMessage.content);
        return;
      }
      updateSessionMessages([
        ...newMessages,
        {
          role: "assistant",
          content: `Error: ${err.response?.data?.detail || err.message || "Request failed."}`,
          timestamp: new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }),
        },
      ]);
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      setLoading(false);
      inputRef.current?.focus();
    }
  };

  const stopMessage = () => {
    abortControllerRef.current?.abort();
  };

  // Auto-create first session if none
  useEffect(() => {
    if (sessions.length === 0) {
      createNewSession();
    } else if (!activeSessionId || !sessions.find((s) => s.id === activeSessionId)) {
      setActiveSessionId(sessions[0].id);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, []);

  return (
    <div className="flex h-screen">
      {/* Sidebar - Session List */}
      <div className="w-56 border-r border-gray-800 bg-gray-900/50 flex flex-col flex-shrink-0">
        <div className="p-3 border-b border-gray-800">
          <button
            onClick={createNewSession}
            className="w-full px-3 py-2 text-xs bg-blue-600 hover:bg-blue-500 text-white rounded-lg font-medium transition-colors"
          >
            + New Chat
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {sessions.map((session) => (
            <div
              key={session.id}
              className={`group flex items-center gap-1 px-3 py-2 rounded-lg cursor-pointer text-xs transition-colors ${
                session.id === activeSessionId
                  ? "bg-gray-800 text-white"
                  : "text-gray-400 hover:bg-gray-800/50 hover:text-gray-200"
              }`}
              onClick={() => setActiveSessionId(session.id)}
            >
              <span className="flex-1 truncate">{session.title}</span>
              <button
                onClick={(e) => { e.stopPropagation(); deleteSession(session.id); }}
                className="opacity-0 group-hover:opacity-100 text-gray-500 hover:text-red-400 text-xs"
              >
                x
              </button>
            </div>
          ))}
        </div>
      </div>

      {/* Main Chat Area */}
      <div className="flex-1 flex flex-col">
        {/* Header */}
        <div className="border-b border-gray-800 px-5 py-3 flex-shrink-0 flex items-center justify-between">
          <div>
            <h1 className="text-base font-bold text-white">AI Stock Expert</h1>
            <p className="text-xs text-gray-500">
              输入股票代码或板块名自动获取数据 | 每个对话独立记忆
            </p>
          </div>
          <span className="text-xs text-gray-600">{messages.length} msgs</span>
        </div>

        {/* Messages */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
          {messages.length === 0 && (
            <div className="text-center py-16">
              <div className="text-4xl mb-4">📈</div>
              <p className="text-gray-400 mb-2">A股投资AI专家</p>
              <p className="text-gray-500 text-sm mb-6">问我关于个股、板块、市场的任何问题</p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2 max-w-xl mx-auto">
                {[
                  "帮我分析贵州茅台600519",
                  "军工板块最近怎么样",
                  "创业板趋势如何",
                  "深科技000021能买吗",
                ].map((q) => (
                  <button
                    key={q}
                    onClick={() => { setInput(q); inputRef.current?.focus(); }}
                    className="text-left text-xs bg-gray-900 border border-gray-800 rounded-lg px-3 py-2.5 text-gray-300 hover:border-blue-700 hover:text-white transition-colors"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg, idx) => (
            <div key={idx} className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}>
              <div className={`max-w-[80%]`}>
                <div className={`flex items-center gap-2 mb-1 ${msg.role === "user" ? "justify-end" : ""}`}>
                  <span className="text-xs text-gray-600">
                    {msg.role === "user" ? "You" : "AI Expert"}
                  </span>
                  {msg.timestamp && <span className="text-xs text-gray-700">{msg.timestamp}</span>}
                  {msg.model && <span className="text-xs text-gray-700 bg-gray-800 px-1.5 rounded">{msg.model}</span>}
                </div>
                <div
                  className={`rounded-xl px-4 py-3 text-sm leading-relaxed ${
                    msg.role === "user"
                      ? "bg-blue-600 text-white whitespace-pre-wrap"
                      : "bg-gray-900 border border-gray-800 text-gray-200 prose prose-invert prose-sm max-w-none prose-headings:text-gray-100 prose-strong:text-white prose-code:text-green-400 prose-code:bg-gray-800 prose-code:px-1 prose-code:rounded prose-li:my-0.5 prose-p:my-2 prose-h3:text-base prose-h4:text-sm prose-table:text-xs"
                  }`}
                >
                  {msg.role === "user" ? msg.content : (
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
                  )}
                </div>
              </div>
            </div>
          ))}

          {loading && (
            <div className="flex justify-start">
              <div className="bg-gray-900 border border-gray-800 rounded-xl px-4 py-3 text-sm text-gray-400">
                <div className="flex items-center gap-2">
                  <div className="flex gap-1">
                    <div className="w-1.5 h-1.5 bg-blue-400 rounded-full animate-bounce" style={{ animationDelay: "0ms" }} />
                    <div className="w-1.5 h-1.5 bg-blue-400 rounded-full animate-bounce" style={{ animationDelay: "150ms" }} />
                    <div className="w-1.5 h-1.5 bg-blue-400 rounded-full animate-bounce" style={{ animationDelay: "300ms" }} />
                  </div>
                  <span>Analyzing...</span>
                </div>
              </div>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>

        {/* Input */}
        <div className="border-t border-gray-800 px-5 py-3 flex-shrink-0">
          <div className="flex gap-2">
            <input
              ref={inputRef}
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && !e.shiftKey && sendMessage()}
              placeholder="输入问题... (股票代码如600519、板块名如军工/半导体 会自动获取数据)"
              className="flex-1 bg-gray-900 border border-gray-700 rounded-xl px-4 py-2.5 text-sm text-white placeholder-gray-500 focus:outline-none focus:border-blue-500 transition-colors"
              disabled={loading}
            />
            <button
              onClick={sendMessage}
              disabled={loading || !input.trim()}
              className="px-4 py-2.5 bg-blue-600 hover:bg-blue-500 text-white text-sm font-medium rounded-xl disabled:opacity-40 transition-colors"
            >
              Send
            </button>
            {loading && (
              <button
                onClick={stopMessage}
                className="px-4 py-2.5 bg-red-600/20 hover:bg-red-600/30 text-red-200 border border-red-500/40 text-sm font-medium rounded-xl transition-colors"
              >
                Stop
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
