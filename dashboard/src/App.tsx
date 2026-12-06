import { useEffect, useState, type ReactNode } from "react";
import { NavLink, Navigate, Route, Routes, useNavigate } from "react-router";
import { signOut } from "./auth";
import { ClaimPage } from "./ClaimPage";
import { InstructionsPage } from "./InstructionsPage";
import { QueuePage } from "./QueuePage";
import { ScoreboardPage } from "./ScoreboardPage";
import { SignInPage } from "./SignInPage";
import { useSession } from "./useSession";

function Header() {
  const session = useSession();
  const navigate = useNavigate();
  const [theme, setTheme] = useState<"dark" | "light">("dark");

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
  }, [theme]);

  return (
    <header className="header">
      <div className="brand">
        <h1>UnderCover</h1>
        <p className="tagline">Travel claims</p>
      </div>
      <nav className="nav">
        <NavLink to="/">Queue</NavLink>
        <NavLink to="/scoreboard">Scoreboard</NavLink>
        <NavLink to="/instructions">Instructions</NavLink>
        {session ? <span>{session.name}</span> : null}
        {session ? (
          <button
            type="button"
            className="secondary"
            onClick={() => {
              void signOut().then(() => navigate("/sign-in"));
            }}
          >
            Sign out
          </button>
        ) : null}
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setTheme(theme === "dark" ? "light" : "dark");
          }}
        >
          {theme === "dark" ? "Light mode" : "Dark mode"}
        </button>
      </nav>
    </header>
  );
}

function SignedIn({ children }: Readonly<{ children: ReactNode }>) {
  const session = useSession();
  let body: ReactNode = children;
  if (session === undefined) body = <p>Checking your sign-in.</p>;
  else if (session === null) body = <Navigate to="/sign-in" replace />;
  return body;
}

export function App() {
  return (
    <div className="shell">
      <Header />
      <Routes>
        <Route path="/sign-in" element={<SignInPage />} />
        <Route
          path="/"
          element={
            <SignedIn>
              <QueuePage />
            </SignedIn>
          }
        />
        <Route
          path="/scoreboard"
          element={
            <SignedIn>
              <ScoreboardPage />
            </SignedIn>
          }
        />
        <Route
          path="/scoreboard/:runId"
          element={
            <SignedIn>
              <ScoreboardPage />
            </SignedIn>
          }
        />
        <Route
          path="/claims/:claimId"
          element={
            <SignedIn>
              <ClaimPage />
            </SignedIn>
          }
        />
        <Route
          path="/instructions"
          element={
            <SignedIn>
              <InstructionsPage />
            </SignedIn>
          }
        />
      </Routes>
    </div>
  );
}
