"""Operation ID -> implemented handler. Paths and schemas stay declared in `contracts.ROUTES`."""

from app.api import attempts, auth, candidate, invitations, metrics, reports, roles

HANDLERS = {
    "getSession": auth.get_session, "login": auth.login, "logout": auth.logout,
    "listRoles": roles.list_roles, "getRole": roles.get_role, "publishRole": roles.publish_role,
    "listAttempts": attempts.list_attempts,
    "listInvitations": invitations.list_invitations, "createInvitation": invitations.create_invitation,
    "revokeInvitation": invitations.revoke_invitation, "exchangeInvitation": invitations.exchange_invitation,
    "getCandidateSnapshot": candidate.get_snapshot, "recordConsent": candidate.record_consent,
    "issueVoiceTicket": candidate.issue_ticket, "withdrawAttempt": candidate.withdraw,
    "finishAttempt": candidate.finish,
    "getReport": reports.get_report, "listTurns": reports.list_turns, "recordDecision": reports.record_decision,
    "getAnalytics": metrics.get_analytics, "getTimings": metrics.get_timings,
}
