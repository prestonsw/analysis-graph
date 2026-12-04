// JupyterLab: open .graph.json files as the analysis-graph canvas, in their own tab.
//
// The tab shows a frame served by the analysis_graph Jupyter server extension, which
// starts one Python process per graph file to run its steps (see jupyter_ext.py).

import { ILayoutRestorer } from "@jupyterlab/application";
import { ICommandPalette, ToolbarButton, WidgetTracker, showErrorMessage } from "@jupyterlab/apputils";
import { URLExt } from "@jupyterlab/coreutils";
import { ABCWidgetFactory, DocumentWidget } from "@jupyterlab/docregistry";
import { IDefaultFileBrowser } from "@jupyterlab/filebrowser";
import { ILauncher } from "@jupyterlab/launcher";
import { ServerConnection } from "@jupyterlab/services";
import { LabIcon, refreshIcon } from "@jupyterlab/ui-components";
import { Widget } from "@lumino/widgets";

const FACTORY = "Analysis Graph";
const FILE_TYPE = "analysis-graph";

const graphIcon = new LabIcon({
  name: "analysis-graph:icon",
  svgstr: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="16" height="16">
  <g class="jp-icon3" fill="#616161">
    <rect x="2" y="4" width="7" height="5" rx="1.2"/>
    <rect x="15" y="2" width="7" height="5" rx="1.2"/>
    <rect x="15" y="15" width="7" height="5" rx="1.2"/>
    <path d="M9 6.5h2.2c1.4 0 1.8.5 1.8 2v-1c0-2 .6-3 2-3V5.7c-.6 0-.8.4-.8 1.8v1c0 2.3-1 3.2-3 3.2H9zM9 7.4h1.8c2 0 3.2.9 3.2 3.2v4.6c0 1.6.3 2.4 1 2.4v1.2c-1.6 0-2.2-1.2-2.2-3.6v-4.6c0-1.6-.6-2.1-2-2.1H9z"/>
  </g>
</svg>`,
});

async function api(method, body) {
  const settings = ServerConnection.makeSettings();
  const url = URLExt.join(settings.baseUrl, "analysis-graph", "sessions");
  const resp = await ServerConnection.makeRequest(url, { method, body: JSON.stringify(body) }, settings);
  if (resp.status === 204) return null;
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || data.message || `HTTP ${resp.status}`);
  return data;
}

const uid = () => Math.random().toString(36).slice(2) + Date.now().toString(36);

class GraphPanel extends Widget {
  constructor(context, app) {
    super();
    this.context = context;
    this.app = app;
    this.client = uid();
    this.addClass("ag-lab-panel");
    this.frame = document.createElement("iframe");
    this.frame.className = "ag-lab-frame";
    this.frame.title = "Analysis graph canvas";
    this.status = document.createElement("div");
    this.status.className = "ag-lab-status";
    this.status.textContent = "Starting Python…";
    this.node.append(this.frame, this.status);
    this.info = null;
    this.onInfo = null;
    this._onMessage = (e) => this.handleMessage(e);
    window.addEventListener("message", this._onMessage);
    this.path = context.path;
    context.ready.then(() => this.start());
    context.pathChanged.connect((_, newPath) => {
      // Renamed or moved: run it from its new place.
      api("DELETE", { path: this.path, client: this.client }).catch(() => {});
      this.path = newPath;
      this.start();
    });
  }

  async start(restart = false) {
    this.status.textContent = restart ? "Restarting Python…" : "Starting Python…";
    this.status.classList.remove("ag-lab-error");
    this.status.hidden = false;
    if (restart) this.frame.src = "about:blank"; // so the old page stops reconnecting
    try {
      const s = await api("POST", { path: this.path, client: this.client, restart });
      this.info = s;
      this.onInfo?.(s);
      this.frame.src = s.url;
      this.frame.onload = () => { this.status.hidden = true; };
    } catch (err) {
      this.status.textContent = `Couldn't start the graph. ${err.message}`;
      this.status.classList.add("ag-lab-error");
    }
  }

  handleMessage(e) {
    if (e.source !== this.frame.contentWindow || e.data?.source !== "analysis-graph") return;
    const { type, path } = e.data;
    if (type === "ag-open" && path) this.app.commands.execute("docmanager:open", { path });
    else if (type === "ag-reveal" && path) this.app.commands.execute("filebrowser:go-to-path", { path });
  }

  dispose() {
    if (this.isDisposed) return;
    window.removeEventListener("message", this._onMessage);
    api("DELETE", { path: this.path, client: this.client }).catch(() => {});
    super.dispose();
  }
}

class GraphFactory extends ABCWidgetFactory {
  constructor(options, app) {
    super(options);
    this.app = app;
  }

  createNewWidget(context) {
    const content = new GraphPanel(context, this.app);
    const widget = new DocumentWidget({ content, context });
    widget.title.icon = graphIcon;
    widget.addClass("ag-lab-document");

    const restart = new ToolbarButton({
      icon: refreshIcon,
      label: "Restart Python",
      tooltip: "Stop the Python process running this graph and start a fresh one (results saved to disk reload)",
      onClick: () => content.start(true),
    });
    const python = new Widget();
    python.addClass("ag-lab-python");
    content.onInfo = (s) => {
      python.node.textContent = s.version ? `Python ${s.version}` : "";
      python.node.title = `Steps run in ${s.python}`;
    };
    widget.toolbar.addItem("restart", restart);
    widget.toolbar.addItem("python", python);
    return widget;
  }
}

const plugin = {
  id: "analysis-graph:plugin",
  description: "Open .graph.json files as an analysis-graph canvas in their own tab.",
  autoStart: true,
  optional: [ILayoutRestorer, ILauncher, ICommandPalette, IDefaultFileBrowser],
  activate: (app, restorer, launcher, palette, browser) => {
    app.docRegistry.addFileType({
      name: FILE_TYPE,
      displayName: "Analysis graph",
      extensions: [".graph.json"],
      mimeTypes: ["application/json"],
      contentType: "file",
      fileFormat: "text",
      icon: graphIcon,
    });

    const factory = new GraphFactory({
      name: FACTORY,
      label: "Analysis Graph",
      fileTypes: [FILE_TYPE],
      defaultFor: [FILE_TYPE],
      readOnly: true, // the canvas saves the file itself
    }, app);
    app.docRegistry.addWidgetFactory(factory);

    const tracker = new WidgetTracker({ namespace: "analysis-graph" });
    factory.widgetCreated.connect((_, widget) => {
      widget.context.pathChanged.connect(() => tracker.save(widget));
      tracker.add(widget);
    });
    if (restorer) {
      restorer.restore(tracker, {
        command: "docmanager:open",
        args: (w) => ({ path: w.context.path, factory: FACTORY }),
        name: (w) => w.context.path,
      });
    }

    app.commands.addCommand("analysis-graph:new", {
      label: (args) => (args.isLauncher ? "Analysis Graph" : "New Analysis Graph"),
      caption: "Create a .graph.json file and open its canvas",
      icon: (args) => (args.isPalette ? undefined : graphIcon),
      execute: async () => {
        const cwd = browser?.model.path ?? "";
        const model = await app.serviceManager.contents.newUntitled({ path: cwd, type: "file", ext: ".graph.json" });
        await app.serviceManager.contents.save(model.path, {
          type: "file", format: "text",
          content: JSON.stringify({ version: 1, nodes: [], edges: [] }, null, 2) + "\n",
        });
        return app.commands.execute("docmanager:open", { path: model.path, factory: FACTORY });
      },
    });
    app.commands.addCommand("analysis-graph:restart", {
      label: "Restart Python for This Graph",
      isEnabled: () => !!tracker.currentWidget,
      execute: () => tracker.currentWidget?.content.start(true),
    });
    launcher?.add({ command: "analysis-graph:new", category: "Other", rank: 1 });
    palette?.addItem({ command: "analysis-graph:new", category: "Analysis Graph" });
    palette?.addItem({ command: "analysis-graph:restart", category: "Analysis Graph" });
  },
};

export default plugin;
