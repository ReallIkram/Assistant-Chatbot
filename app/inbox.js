const login = document.querySelector("#login");
const status = document.querySelector("#status");
const messages = document.querySelector("#messages");
let token;

async function api(path, body) {
  const headers = { Authorization: `Bearer ${token}` };
  const options = { headers, cache: "no-store" };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Request failed.");
  return result;
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

async function load() {
  const inbox = await api("/api/inbox");
  messages.replaceChildren();
  for (const message of inbox) {
    const card = document.createElement("article");
    const body = element("p", message.body);
    body.className = "message";
    card.append(element("h2", `+${message.sender}`), body, element("p", message.reason ?? ""));
    if (message.state === "review") {
      const draft = document.createElement("textarea");
      draft.setAttribute("aria-label", "Reply");
      draft.value = message.draft ?? "";
      draft.rows = 4;
      draft.maxLength = 3500;
      const approve = element("button", "Send reply");
      const reject = element("button", "Reject");
      async function decide(action, payload) {
        approve.disabled = reject.disabled = true;
        try {
          const result = await api(`/api/inbox/${encodeURIComponent(message.id)}/${action}`, payload);
          await load();
          status.textContent = result.state === "sent" ? "Meta accepted the reply."
            : result.state === "rejected" ? "Reply rejected." : result.reason;
        } catch (error) {
          status.textContent = error.message;
          approve.disabled = reject.disabled = false;
        }
      }
      approve.onclick = () => decide("approve", { reply: draft.value });
      reject.onclick = () => decide("reject", {});
      card.append(draft, approve, reject);
    }
    messages.append(card);
  }
  status.textContent = inbox.length ? "" : "The inbox is empty.";
}

login.onsubmit = async (event) => {
  event.preventDefault();
  const input = document.querySelector("#token");
  if (input.value) token = input.value;
  messages.replaceChildren();
  try {
    await load();
    input.value = "";
    input.required = false;
  } catch (error) {
    status.textContent = error.message;
  }
};
