import { useNavigate } from "react-router";
import { useAuth } from "../context/AuthContext";

/** For a demo guest who has used up the demo: leave it and sign up. */
export default function CreateAccountButton({ className = "" }: { className?: string }) {
  const { logout } = useAuth();
  const navigate = useNavigate();
  return (
    <button
      type="button"
      className={`btn btn-primary btn-sm ${className}`}
      onClick={() => {
        logout();
        navigate("/login?mode=signup");
      }}
    >
      Create free account
    </button>
  );
}
