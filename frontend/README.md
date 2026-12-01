# OutreachOS web

Next.js front end for OutreachOS. See the [root README](../README.md) for setup and the
[architecture doc](../docs/ARCHITECTURE.md#frontend-frontend) for how it is structured.

```bash
npm run dev         # http://localhost:3000, proxies /api to BACKEND_URL (default http://localhost:8000)
npm run typecheck && npm run lint && npm test && npm run build
npm run test:e2e    # needs the full stack running
```
