import { useNavigate } from "react-router";

/** For a demo guest: create an account, which keeps what they did in the demo. */
export default function CreateAccountButton({ className = "" }: { className?: string }) {
  const navigate = useNavigate();
  return (
    <button type="button" className={`btn btn-primary btn-sm ${className}`} onClick={() => navigate("/login?mode=signup")}>
      Create free account
    </button>
  );
}
