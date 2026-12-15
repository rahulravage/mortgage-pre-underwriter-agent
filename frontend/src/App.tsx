import { useEffect, useState } from "react";

interface ServiceHealth {
  name: string;
  port: number;
  path: string;
  status: "checking" | "ok" | "error";
  detail?: string;
}

const INITIAL_SERVICES: ServiceHealth[] = [
  { name: "Backend API (/readyz)", port: 8000, path: "/readyz", status: "checking" },
  { name: "Isolated MCP Rules (/healthz)", port: 8001, path: "/healthz", status: "checking" },
  { name: "Mock LOS Simulator (/healthz)", port: 8002, path: "/healthz", status: "checking" },
];

export default function App() {
  const [services, setServices] = useState<ServiceHealth[]>(INITIAL_SERVICES);

  useEffect(() => {
    const host = window.location.hostname;
    INITIAL_SERVICES.forEach(async (svc, idx) => {
      try {
        const res = await fetch(`http://${host}:${svc.port}${svc.path}`);
        const data = await res.json();
        setServices((prev) =>
          prev.map((item, i) =>
            i === idx
              ? { ...item, status: res.ok ? "ok" : "error", detail: JSON.stringify(data) }
              : item
          )
        );
      } catch (err) {
        setServices((prev) =>
          prev.map((item, i) =>
            i === idx ? { ...item, status: "error", detail: String(err) } : item
          )
        );
      }
    });
  }, []);

  return (
    <main style={{ maxWidth: 820, margin: "48px auto", padding: "0 20px" }}>
      <h1 style={{ color: "#1b365d", marginBottom: 6 }}>
        Mortgage Pre-Underwriter Agent — MVP Console
      </h1>
      <p style={{ color: "#475569", marginTop: 0 }}>
        US-01 Boilerplate Status · 6-Service Dockerized Stack (Postgres, Redis, MCP Rules, Backend, Mock LOS, UI)
      </p>

      <section style={{ display: "grid", gap: 12, marginTop: 24 }}>
        {services.map((svc) => (
          <div
            key={svc.name}
            style={{
              background: "#ffffff",
              border: "1px solid #e2e8f0",
              borderRadius: 10,
              padding: 16,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 16,
            }}
          >
            <div>
              <div style={{ fontWeight: 600 }}>{svc.name}</div>
              {svc.detail && (
                <code style={{ fontSize: 12, color: "#475569", wordBreak: "break-all" }}>
                  {svc.detail}
                </code>
              )}
            </div>
            <span
              style={{
                padding: "4px 10px",
                borderRadius: 999,
                fontSize: 12,
                fontWeight: 600,
                background:
                  svc.status === "ok"
                    ? "#dcfce7"
                    : svc.status === "error"
                    ? "#fee2e2"
                    : "#f1f5f9",
                color:
                  svc.status === "ok"
                    ? "#166534"
                    : svc.status === "error"
                    ? "#991b1b"
                    : "#475569",
              }}
            >
              {svc.status.toUpperCase()}
            </span>
          </div>
        ))}
      </section>
    </main>
  );
}
