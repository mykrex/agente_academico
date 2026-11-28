import { NavLink, Route, Routes } from "react-router-dom";
import Chat from "./pages/Chat";
import Admin from "./pages/Admin";
 
export default function App() {
  return (
    <div className="app">
      <nav>
        <NavLink to="/">Chat</NavLink>
        <NavLink to="/admin">Admin</NavLink>
      </nav>
      <Routes>
        <Route path="/" element={<Chat />} />
        <Route path="/admin" element={<Admin />} />
      </Routes>
    </div>
  );
}
 