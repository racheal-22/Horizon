# Horizon - Student Analytics Platform

A Django-based Student Analytics Platform that transforms raw school ERP data into meaningful academic insights for Parents, Teachers, and School Management.

---

## Features

- Parent Analytics Dashboard
- Student Academic Performance
- Attendance Analytics
- Subject-wise Performance Analysis
- Subject Growth Journey
- Library Analytics
- Project Tracking
- Achievement Tracking
- Remedial Learning Analysis
- AI Generated Student Summary
- Multi Academic Year Comparison
- Secure Role-based Login

## Dashboard cache and workers

Django, the Celery worker, and Celery Beat share the same Redis configuration.
`REDIS_CACHE_URL` defaults to Redis database 1. `CELERY_BROKER_URL` defaults to
database 0, and `CELERY_RESULT_BACKEND` defaults to the broker URL.

After deploying dashboard code, restart the existing web, worker, and Beat
processes so they load the same task definitions and schedule. Start a single
Beat process with `python -m celery -A horizons beat --loglevel=info`. For local
Windows development, run the worker with
`python -m celery -A horizons worker --pool=solo --loglevel=info`.
To prewarm the cache immediately after the worker is ready, run
`python -m celery -A horizons call app.tasks.warm_dashboard_caches`.

Beat refreshes the principal and superadmin landing data every four minutes.
The ETL task invalidates dashboard data and queues a warm-up when it finishes.
For future dashboards, use `app.dashboard_cache.dashboard_data` with a scope
derived after authorization that includes the school, user when personalized,
and any filters affecting the result. Add shared landing data to
`app.tasks.warm_dashboard_caches` and put slow external requests in Celery tasks.

---

## Tech Stack

### Backend
- Python 3
- Django
- Django ORM
- Django Templates
- Django Management Commands

### Database
- PostgreSQL
- MySQL (Source ERP Database)

### Frontend
- HTML5
- CSS3
- JavaScript (ES6)
- Bootstrap 5
- Chart.js

### Data Processing
- ETL Pipeline
- Bulk Database Operations
- Data Synchronization
- Batch Processing

### AI
- OpenAI API
- Prompt Engineering
- Student Performance Analysis
- Career Recommendation Context Generation

### Deployment
- Linux
- Gunicorn
- Nginx
- Systemd
- Azure Virtual Machine

### Version Control
- Git
- GitHub

---

# Project Architecture

```
MySQL ERP Database
        │
        ▼
Django Management Commands
        │
        ▼
Data Migration & ETL
        │
        ▼
PostgreSQL
        │
        ▼
Analytics Engine
        │
        ▼
AI Summary Generator
        │
        ▼
Parent Dashboard
```

---

# Project Modules

- Authentication
- School Management
- Academic Year Management
- Student Management
- Parent Management
- Teacher Management
- Attendance Module
- Examination Module
- Marks Module
- Subject Analytics
- Library Analytics
- Project Analytics
- Achievement Analytics
- Remedial Analytics
- AI Summary Engine
- Dashboard

---

# Analytics Included

- Overall Performance
- Subject Performance
- Subject Growth
- Academic Comparison
- Yearly Trends
- Attendance Analysis
- Reading Habits
- Achievement Analysis
- Project Participation
- Remedial Learning Analysis
- AI Student Insights

---

# Technologies Used

| Category | Technology |
|----------|------------|
| Language | Python |
| Framework | Django |
| Database | PostgreSQL, MySQL |
| Frontend | HTML, CSS, JavaScript |
| UI | Bootstrap 5 |
| Charts | Chart.js |
| AI | OpenAI API |
| Web Server | Gunicorn |
| Reverse Proxy | Nginx |
| OS | Linux |
| Cloud | Microsoft Azure |
| Version Control | Git, GitHub |

---

# Installation

```bash
git clone https://github.com/<username>/horizon.git

cd horizon

python -m venv venv

source venv/bin/activate

pip install -r requirements.txt

python manage.py migrate

python manage.py runserver
```

---

# Future Enhancements

- Teacher Dashboard
- Principal Dashboard
- Admin Dashboard
- AI Career Guidance
- Predictive Student Analytics
- REST APIs
- Mobile Application
- Real-time Notifications

---

## Author

**Racheal Pereira**

Software Engineer | Python | Django | PostgreSQL | AI Integration | Azure
