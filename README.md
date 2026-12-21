# 🏴‍☠️ MCP Treasure Hunter

**A little digital treasure hunt for curious people.**

Hi, I'm **Dewlo**. I'm not a trained software developer. I like tinkering, solving little problems, and seeing what happens when curiosity and a bit of AI-assisted vibe coding meet. This project started with a simple thought: there are so many MCP servers out there, and surely some of them are useful, odd, delightful, or all three. Why not make exploring them fun?

That's what Treasure Hunter is for. It's still a little rough around the edges, but it works, and I'd love for you to come explore with me.

## What can you do with it?

- 🔎 **Explore Everything:** Look through MCP servers and search for things that catch your eye.
- 💎 **Find My Gems:** Tell it what interests you and see what might be worth a look.
- 🎲 **Surprise Me:** Take a detour into the unexpected.
- ⭐ **Keep your finds:** Favourite, label, and take notes on discoveries.
- 📊 **Get some context:** See available community activity signals, not a promise that something is safe or good.
- 📝 **Take your notes with you:** Export reports in Markdown, HTML, CSV, or JSON.

An **MCP server** is a tool or service that can help AI applications connect to other capabilities. You don't need to install or run any of the servers you discover just to browse them here. Treasure Hunter is a *discovery companion*, not a security scanner or an automatic installer.

## Come on in: first run on Windows

You'll need **Python 3.11 or newer**, an internet connection for the first inventory collection, and PowerShell. You don't need VS Code or a paid AI account.

Download or clone this repository, open PowerShell **inside its folder**, and paste these commands one at a time:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

Now let's bring in a *small* starter batch from the Official MCP Registry. This isn't a bundled database, and it isn't the whole registry. It's just enough to get us exploring:

```powershell
.\.venv\Scripts\mcp-treasure-hunter.exe inventory collect --db data/inventory.db --limit 10 --max-pages 2
.\.venv\Scripts\mcp-treasure-hunter.exe classify init --db data/inventory.db
.\.venv\Scripts\mcp-treasure-hunter.exe inventory status --db data/inventory.db
```

If the status shows more than zero servers, we're ready to open the treasure chest:

```powershell
.\.venv\Scripts\mcp-treasure-hunter.exe web --db data/inventory.db
```

Open the local address it prints. Leave the terminal running while you explore. If the default port is busy, try `--port 8766` on the `web` command.

**First things to try:** Create a profile, add something you're interested in, hit **Find My Gems**, then try **Surprise Me**. Favourite something, write a note, and come back later. Your collection should still be there.

### If you get stuck

- **Zero servers?** The collection may have failed, the registry may be unavailable, or you may be rate-limited. Check the collection output and try again later.
- **Search isn't finding anything?** Run `classify init` using the same `--db` path.
- **Command not found?** Make sure you're inside the project folder and using the `.\.venv\Scripts\` prefix shown above.
- **Port already in use?** Add `--port 8766` to the web command.
- **Need a fuller walkthrough?** See [the first-run guide](docs/first-run.md).

Your database, profiles, favourites, notes, and reports stay on your computer. Please don't upload them to a public bug report.

## A few honest beta notes

This is an **early beta**, not a polished commercial app. The registry changes, some listings may be incomplete or out of date, and recommendations are simple matches based on metadata and the interests you give it. Stars and downloads aren't user counts, quality scores, or safety guarantees. Please check any MCP server yourself before deciding to install it.

For now we're exploring the **Official MCP Registry**. Other registries and optional browser-interest ideas are parked for later. Browser history is **not collected**.

## Tell me what you find

I'd love to hear what worked, what confused you, and what weird or wonderful server you stumbled across. That's how this gets better. Use [GitHub Issues](https://<scrubbed-url-domain>/Dewlos/mcp-treasure-hunter/issues) for bugs, ideas, or discovery feedback. Please remove private paths, tokens, profile exports, and notes from screenshots and logs before posting.

This project is shared under the [MIT License](LICENSE). Created by **Dewlo**, with curiosity, experimentation, and a fair bit of vibe coding.

Happy hunting! 💎

## For folks who like the technical bits

The application uses Python's standard library at runtime and SQLite for local storage. To run offline tests after installing the optional dev tools:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
```

The collection CLI supports `inventory resume`, `inventory validate`, and export commands. More detail lives in `docs/`. No MCP servers are executed during discovery.
