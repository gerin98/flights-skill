// One instance per MCP Apps iframe. Only the embedding host may supply results.
function connectFlights(onResult, onFailure) {
  const pending = new Map();
  let sequence = 0;
  let ready = false;
  let capabilities = {};
  let parentOrigin = "*";
  let lastData;
  const embedded = window.parent !== window;

  function send(message) {
    window.parent.postMessage({jsonrpc: "2.0", ...message}, parentOrigin);
  }

  function request(method, params, timeout = 15000) {
    return new Promise((resolve, reject) => {
      const id = ++sequence;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error("No response from the host."));
      }, timeout);
      pending.set(id, {resolve, reject, timer});
      send({method, params, id});
    });
  }

  function unpack(result) {
    if (result?.isError) throw new Error("Tool call failed.");
    if (result?.structuredContent) return result.structuredContent;
    if (result?.content?.[0]?.text) return JSON.parse(result.content[0].text);
    return result;
  }

  function receive(result) {
    try {
      const data = unpack(result);
      if (!data?.search || !Array.isArray(data.itineraries)) return;
      if (lastData === data) return;
      lastData = data;
      onResult(data);
    } catch {
      onFailure("Couldn’t display these flights. Try a new search.");
    }
  }

  function theme(context) {
    if (["dark", "light"].includes(context?.theme)) {
      document.documentElement.dataset.theme = context.theme;
    }
  }

  function resize() {
    const height = Math.ceil(document.body.getBoundingClientRect().height);
    if (ready) send({method: "ui/notifications/size-changed", params: {height}});
    else window.openai?.notifyIntrinsicHeight?.(height);
  }

  function message(event) {
    const rpc = event.data;
    if (event.source !== window.parent || rpc?.jsonrpc !== "2.0") return;
    if (parentOrigin !== "*" && event.origin !== parentOrigin) return;
    if (!rpc.method && pending.has(rpc.id)) {
      const {resolve, reject, timer} = pending.get(rpc.id);
      clearTimeout(timer);
      pending.delete(rpc.id);
      if (rpc.error) reject(new Error("Host declined the request."));
      else {
        if (event.origin && event.origin !== "null") parentOrigin = event.origin;
        resolve(rpc.result);
      }
      return;
    }
    switch (rpc.method) {
      case "ui/notifications/tool-result": receive(rpc.params); break;
      case "ui/notifications/host-context-changed": theme(rpc.params); break;
      case "ui/notifications/tool-cancelled": onFailure("Flight search cancelled."); break;
      case "ui/resource-teardown":
        send({id: rpc.id, result: {}});
        window.removeEventListener("message", message);
        break;
    }
  }

  async function start() {
    if (embedded) {
      window.addEventListener("message", message);
      new ResizeObserver(resize).observe(document.body);
    }
    window.addEventListener("openai:set_globals", event => {
      if (ready) return;
      theme(event.detail?.globals);
      if (event.detail?.globals?.toolOutput) receive(event.detail.globals.toolOutput);
    });
    theme(window.openai);
    if (window.openai?.toolOutput) receive(window.openai.toolOutput);
    if (!embedded) return;
    try {
      const host = await request("ui/initialize", {
        appInfo: {name: "flight-comparison", version: "1.0.0"},
        appCapabilities: {}, protocolVersion: "2026-01-26"
      });
      ready = true;
      capabilities = host.hostCapabilities ?? {};
      theme(host.hostContext);
      if (lastData && capabilities.serverTools && !window.openai?.callTool) onResult(lastData);
      send({method: "ui/notifications/initialized", params: {}});
      resize();
    } catch {
      if (!lastData && !window.openai) onFailure("Open this view in an MCP Apps host.");
    }
  }

  async function call(name, args) {
    if (ready && capabilities.serverTools) {
      return unpack(await request("tools/call", {name, arguments: args}, 120000));
    }
    if (window.openai?.callTool) return unpack(await window.openai.callTool(name, args));
    throw new Error("The host cannot call tools.");
  }

  function bookingLink(anchor, url, onError) {
    const href = new URL(url);
    if (href.origin !== "https://www.google.com" || href.pathname !== "/travel/flights/search") {
      throw new Error("Invalid Google Flights link.");
    }
    anchor.href = href.href;
    anchor.target = "_blank";
    anchor.rel = "noreferrer noopener";
    anchor.addEventListener("click", async event => {
      try {
        if (ready && capabilities.openLinks) {
          event.preventDefault();
          const reply = await request("ui/open-link", {url: href.href});
          if (reply?.isError) onError();
        } else if (window.openai?.openExternal) {
          event.preventDefault();
          await window.openai.openExternal({href: href.href, redirectUrl: false});
        }
      } catch {
        onError();
      }
    });
  }

  return {
    start, call, bookingLink,
    canCall: () => Boolean((ready && capabilities.serverTools) || window.openai?.callTool)
  };
}
