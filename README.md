**IDEA:**

Shuttle coordination for companies to optimize shuttle routes with consideration of employee locations, pickup hubs (considering park-and-ride, nearby public transit, etc), shuttle tracking, and user notifications.

**Project Title/Name** - **ShuttleScope 🔭**

## Run the local class demo

Start Docker Desktop and run this command from the repository root.

```sh
docker compose -f docker-compose.demo.yml up --build -d
```

Open [ShuttleScope Demo](http://localhost:5273/). The demo runs on localhost with its own accounts, sample Maps data, and simulated GPS. See the [class demo runbook](CLASS_DEMO.md) for the sign-ins, presentation walkthrough, and optional live Google Maps setup.

**Abstract (300-500 words)**

Many large enterprises in the Bay Area offer a complimentary shuttle for their employees to and from their regional offices. For employers, this complimentary shuttle can help increase employee retention while cutting real estate costs as they no longer need as many parking spots. For employees, using the shuttle service can reduce the stress of commuting, which often means a higher morale.

However, enterprises face a critical efficiency problem when they reach this scale. They need to minimize the number of routes, travel times and the number of shuttles while maximizing the number of employees on these shuttles.

Our solution is ShuttleScout, a mobile and web application that makes it easy for enterprises to coordinate their shuttle fleet. Enterprises simply provide a list of employees and a number of shuttles, and ShuttleScout optimizes the route. Each shuttle route takes into account travel time and automatically texts employees when the shuttle is nearby. In addition, the enterprise can easily broadcast changes to their shuttle routes to relevant employees via phone notifications.

We plan to offer quality-of-life features such as nearby park-and-ride lots and costs, nearby public transportation options for the “last mile”, and pickup hub location information such as bike parking, nearby establishments, and parking options. Administrators will have options to add, remove, or edit information about employee quantities and locations, shuttle information, and route timing preferences in order to see possible and optimized information about routes.

We plan to utilize a variety of enterprise technologies for this application, such as: GitHub, Amazon Web Services, CI/CD, PostgreSQL, and mapping API services. We also plan to make our service highly available, scalable and idempotent so that both employees and employers can maintain a high degree of confidence in our service.

The main goal of this project is to provide a solution to fleet management so that enterprises can focus on their core business rather than dedicating a huge number of resources for this optimization problem.

**Potential Features:**

- Interactive map showing directions to get to the pickup hub
- Show pickup hub information (park and ride fees, nearby free parking, nearby public transit, nearby bike parking)
- Broadcast user notifications for shuttle eta (eg. “Your shuttle will be at [name] pickup up in 5 minutes”)
- Admin should be able to see and pick shuttle routes from a pool of options that consider where employees are located, possible routes, and time estimations
- Show shuttle current location along route
- Admin dashboard to input number of shuttles, shuttle capacity, add/remove/edit employees and employee information
- Show shuttle hub nearby establishments (e.g. cafes for morning coffee or restaurants for drop-off happy hours)

**Extra Features (time permitting):**

- Display shuttle fullness
- Information about number of employees getting on at each stop (for future planning purposes)
- Carpool coordination (employees who live near each other can carpool to shuttle hub)
- Other vehicles, such as vans or cars
- Track which employee is on which shuttle

**Project Milestones (Including Dates)**

1. 10/9 - Publish public GitHub repository & craft CI/CD pipeline
2. 10/13 - Design APIs & Database Schema
3. 10/20 - Build UI wireframes & define frontend functionality
4. 10/24 - Build the core algorithmic logic that forms efficient routes
5. 10/31 - Integrate mapping API and business logic so that routes are realistic
6. 11/15 - Flesh out frontend; UI complete and prototype completed
7. 11/22 - Develop and deploy user notifications via AWS
8. 11/31 - Deploy service to the cloud and ensure it is operational

**Project Requirements, Equipment, Risks**

- Map API to discern directions and available pickup hubs
- PostgreSQL
- GitHub
- Amazon Web Services
- Google Maps Geolocation API?
- Create an account and log in

**Users**:

- View pick up locations near user area
- The user should be able to see shuttle departure and arrival time
- The user should be able to receive notifications about delays
- Admins can create and remove employees
- Admins create and manage shuttle routes
- Admins can view employee needs depending on geographical location

**Risks**: shuttle capacity overloads, privacy risks concerning location/data leaks, reliability of service concerning shuttle times/etas
