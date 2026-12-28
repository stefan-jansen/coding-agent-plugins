---
description: Unified view of work, system, and memory state
allowed-tools: [Read, Bash, Glob]
argument-hint: "[verbose]"
---

# System Status

Comprehensive view of work state, git status, and system health.

**Input**: $ARGUMENTS

## Usage

```bash
/status           # Quick overview
/status verbose   # Extended information
```

## Output Sections

### 📋 WORK STATUS
```
🟢 Newest: [work-unit]
   Stage: request|spec|plan|result
   Issues: 3 of 5 closed
```

### 🔀 GIT STATUS
```
🌳 Branch: main
📝 Changes: 3 modified, 1 staged, 2 untracked
📥 Last: abc123 - feat: add auth (2 hours ago)
```

### ⚙️ SYSTEM STATUS
```
🏗️  Framework: Claude Code v3.0 ✅
💾 Memory: 5 files, 24KB
```

### 🧠 MEMORY STATUS (verbose only)
```
🔄 Recent updates: 2 files in last hour
🔗 Transitions: 5 saved
```

### 🎯 NEXT STEPS
```
➡️ Continue with: /next-issue
➡️ Commit changes: /git commit
```

## Checks Performed

- Most recently changed folder in `.workspace/work/`
- Its stage from the files it holds: `prompts/`, `spec.md`, `plan.md`, `result.md`
- Open and closed issues of the milestone that `plan.md` names, with `gh`
- Git branch and changes
- Framework directory structure
- Memory file count and size
