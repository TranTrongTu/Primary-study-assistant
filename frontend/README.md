# Dolphin frontend

React 19 and Vite. How to run the whole project is in the [main README](../README.md#run-it-locally); this page covers the frontend only.

```sh
cp .env.example .env      # VITE_API_URL, must end with /api
npm install
npm run dev               # http://localhost:5173
```

| Command | What it does |
|---|---|
| `npm run build` | Production build in `dist/` |
| `npm run preview` | Serves that build locally |
| `npm run lint` | ESLint |
| `npm test` | Vitest, once (`npm run test:watch` keeps running) |

`VITE_API_URL` is built into the bundle, so redeploy after changing it. CI uses Node.js 22.

## Structure

```
src/
├── api/          axios client: adds the token, handles expired logins
├── components/   shared UI
├── features/     one folder per feature: auth, chat, documents, flashcard, home,
│                 interactions, open_ended, quiz, ttr (gap fill)
├── pages/        AuthPage, HomePage, InteractionPage
└── utils/
```

Routing uses `HashRouter`. Pages other than the login page load only when they are opened.
