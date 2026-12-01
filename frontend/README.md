# EasyBook demo frontend (FYP2)

React + Ant Design, adapted from the main FYP's customer frontend: the same layout, styles
(`src/app/styles.css` is copied unchanged; FYP2 additions are in `src/app/fyp2.css`) and page
structure, with a smaller data layer for the FYP2 API in `../server`.

```bash
npm install
npm run dev        # http://127.0.0.1:5173, proxies /api to http://127.0.0.1:8000
```

Start the API first from the repo root: `python -m uvicorn server.app:create_app --factory --port 8000`.

| Route | Page |
| --- | --- |
| `/browse` | Home: request box, categories, shop suggestions |
| `/browse/services/group/:group`, `/browse/services/category/:category` | Shop catalogue |
| `/shops/:vendorId` | Shop details, packages and the day's timetable |
| `/plan` | IARS planner: conversation, interpreted requirements, ranked schedules |
| `/bookings` | Your bookings, with cancel |
| `/login` | Log in / register |

Dropped from the main FYP: vendor portal, study mode, arrival PINs, staff and resource choice,
alternative-time proposals and the streamed search. Category illustrations are resized copies of
the main FYP's images.
