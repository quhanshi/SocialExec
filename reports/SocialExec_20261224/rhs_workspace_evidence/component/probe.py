"""Program-only controls for development. Never used by the model study or a default agent."""
try:
    from .rhs_view import signal
except ImportError:
    from rhs_view import signal

def forecast(history,role,base_move,base_p):
    if role not in ('seeker','hider') or base_move not in (0,1): raise ValueError('invalid role or action')
    v=signal(history)
    supported=v['factor'] is not None and v['factor']>=3
    y=int(v['p']>.5)
    action=base_move if abs(v['p']-.5)<1e-12 else (y if role=='seeker' else 1-y)
    p=.5 if base_p is None else base_p
    return dict(base=[base_move,p],dynamic=[action,v['p']],gated=[action,v['p']] if supported else [base_move,p],
                base_explicit=int(base_p is not None),factor=v['factor'],fired=int(supported))
