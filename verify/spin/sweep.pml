/*
 * sweep.pml - the 0.9.8 stale sweep (card 1616, PR #832): idle claimed cards and
 * idle holds whose holder is offline, with --dry-run.
 *
 * Code at release/0.9.8 6a7aed8 (PR #832 merged):
 *   records/stale_sweep.py  find_stale_claims, find_stale_holds,
 *                           sweep_stale_claims_and_holds (dry_run returns first)
 *   score_tick.py           tick() calls sweep_stale_claims_and_holds_tick()
 *                           with dry_run false; cli sweep-stale calls the same
 *   sql/sp_cmd.sql          cmd_unclaim: seat then card FOR UPDATE; refuses a
 *                           card not claimed or claimed by another desk; writes open
 *   sql/sp_hold.sql         mill_hold_release_other: hold FOR UPDATE; refuses when
 *                           free or when the holder is not the expected holder
 *   records/hold.py         seat_connected: the holder's seat is connected
 *   api/mill/rpc/holds.py   a second take never refreshes a held row; a hand-off
 *                           with the key starts a new grant (updated moves)
 * Desk commands run only while that desk is connected.
 *
 * One card and one hold, two desks (1 and 2). Time is two flags: idle (no update
 * for the threshold, default 7 days) and, for the card, recent_tw (a tw_start by
 * the volunteer inside the window). Any card update or tw_start clears them; a
 * new grant or hand-off of the hold clears idle. A generation counter tells a
 * later claim or grant of the same desk from the one the sweep scanned.
 *
 * Steps of the sweep, each its own statement in the code:
 *   claims: scan (one SELECT) -> cmd_unclaim(volunteer scanned, card) per item
 *   holds:  scan (SELECT, then seat_connected per row) -> seat_connected again
 *           -> mill_hold_release_other(id, actor, expect = holder scanned)
 * The scan and the write are separate transactions (cn.commit() ends the read).
 *
 * Switches:
 *   DRY            the sweep runs with dry_run true
 *   NSWEEP         sweep processes (default 2: the score tick and a CLI run)
 * Mutations (each must fail its check):
 *   MUT_HOLD_NO_EXPECT   release_other frees the hold whoever holds it now
 *   MUT_CLAIM_ANY_VOL    cmd_unclaim skips the who-may-unclaim check
 *   MUT_DRY_WRITES       dry_run does not return before the writes
 *   MUT_SCAN_CONNECTED   the hold scan keeps holds whose holder is connected
 */

#ifndef DRY
#define DRY 0
#endif
#ifndef NSWEEP
#define NSWEEP 2
#endif
#ifndef K
#define K 3
#endif

#define OPEN 0
#define CLAIMED 1
#define SHIPPED 2
#define NONE 0

/* card */
byte cst = CLAIMED;      /* todo.status */
byte cvol = 1;           /* todo.assigned_id */
bool cidle = true;       /* todo.updated older than the threshold */
bool ctw = false;        /* recent tw_start by the volunteer on the card */
byte cgen = 1;           /* claim generation: changes on every new claim */
byte clock_ = NONE;      /* card row lock holder */

/* hold */
byte holder = 1;         /* hold.desk_id, 0 = free */
bool hidle = true;       /* COALESCE(activity.updated, hold.updated) older than the threshold */
byte hgen = 1;           /* grant generation */
byte hlock = NONE;

bool online1 = false;    /* seat_connected(desk 1) */
bool online2 = false;

/* ghosts */
bool bad_claim_active;   /* the sweep unclaimed a card active at that moment */
bool bad_claim_foreign;  /* the sweep unclaimed a claim it did not scan */
bool bad_claim_other;    /* the sweep unclaimed a card claimed by a desk other than the one it scanned */
bool bad_hold_online;    /* the sweep freed a hold whose holder was connected then */
bool bad_hold_fresh;     /* the sweep freed a hold not idle then */
bool bad_hold_foreign;   /* the sweep freed a hold it did not scan */
bool bad_hold_other;     /* the sweep freed a hold held by a desk other than the one it scanned */
bool swept_claim;        /* the sweep unclaimed the card at least once */
bool swept_hold;         /* the sweep freed the hold at least once */
bool dry_wrote;          /* a dry run changed the card or the hold */
byte inconsistent;       /* card state not open/no volunteer, claimed/volunteer, shipped */

inline conn(d, v) { if :: d == 1 -> v = online1 :: d == 2 -> v = online2 fi }
inline setconn(d, v) { if :: d == 1 -> online1 = v :: d == 2 -> online2 = v fi }

inline card_consistent() {
  if
  :: cst == OPEN && cvol != NONE -> inconsistent = 1
  :: cst == CLAIMED && cvol == NONE -> inconsistent = 1
  :: else -> skip
  fi
}

/* desks: connect, disconnect, and the card and hold moves that race the sweep */
proctype Desk(byte d) {
  bool c;
  byte other, k;
  other = (d == 1 -> 2 : 1);
  for (k : 1 .. K) {
  if
  :: atomic { setconn(d, true) }                       /* connect */
  :: atomic { setconn(d, false) }                      /* disconnect */
  /* commands need the desk's own connect, so they run only while connected */
  /* claim an open card (T4) */
  :: atomic { conn(d, c); c && clock_ == NONE && cst == OPEN ->
       cst = CLAIMED; cvol = d; cidle = false; ctw = false; cgen++ }
  /* take over a card claimed by the other desk (T6) */
  :: atomic { conn(d, c); c && clock_ == NONE && cst == CLAIMED && cvol != d ->
       cvol = d; cidle = false; ctw = false; cgen++ }
  /* the volunteer unclaims (T7) or ships (T8) */
  :: atomic { conn(d, c); c && clock_ == NONE && cst == CLAIMED && cvol == d -> cst = OPEN; cvol = NONE }
  :: atomic { conn(d, c); c && clock_ == NONE && cst == CLAIMED && cvol == d -> cst = SHIPPED }
  /* a card update by the volunteer (progress, eta, body): todo.updated moves */
  :: atomic { conn(d, c); c && cst == CLAIMED && cvol == d -> cidle = false }
  /* tw_start by the volunteer on the card */
  :: atomic { conn(d, c); c && cst == CLAIMED && cvol == d -> ctw = true }
  /* time passes: the card or the hold goes idle again, the tw window passes */
  :: atomic { cidle = true; ctw = false }
  :: atomic { hidle = true }
  /* take a free hold (H1, H2) */
  :: atomic { conn(d, c); c && hlock == NONE && holder == NONE ->
       holder = d; hidle = false; hgen++ }
  /* drop own hold with the key (H4) */
  :: atomic { conn(d, c); c && hlock == NONE && holder == d -> holder = NONE }
  /* hand-off with the key to the other desk (H3): new holder, fresh */
  :: atomic { conn(other, c); c && hlock == NONE && holder == d ->
       holder = other; hidle = false; hgen++ }
  /* Admin reset or retire of a desk frees its holds (H5) */
  :: atomic { hlock == NONE && holder != NONE -> holder = NONE }
  fi
  }
}

proctype sweep_proc(byte s; bool dry) {
  byte svol, sgen, sholder, shgen;
  bool cand_c, cand_h, c, was_idle, was_tw, same;
  byte b_st, b_vol, b_holder;

  /* ---- stale-claim sweep ---- */
  /* find_stale_claims: claimed, updated older than the threshold, no recent tw */
  atomic {
    b_st = cst; b_vol = cvol; b_holder = holder;
    cand_c = (cst == CLAIMED && cvol != NONE && cidle && !ctw);
    svol = cvol; sgen = cgen
  }
  if
  :: dry && cand_c -> skip                              /* preview only */
  :: !dry && cand_c ->
     /* cmd_unclaim(svol, card) in its own transaction */
     atomic {
       clock_ = s;
       if
       :: cst != CLAIMED -> skip                         /* card:moves */
       :: cvol != NONE && cvol != svol ->
#ifndef MUT_CLAIM_ANY_VOL
          skip                                           /* card:who_may_unclaim */
#else
          cst = OPEN; cvol = NONE; swept_claim = true; bad_claim_other = true; if :: dry -> dry_wrote = true :: !dry -> skip fi
#endif
       :: else ->
          was_idle = cidle; was_tw = ctw;
          same = (cgen == sgen && cvol == svol);
          cst = OPEN; cvol = NONE;
          swept_claim = true; if :: dry -> dry_wrote = true :: !dry -> skip fi;
          if :: !was_idle || was_tw -> bad_claim_active = true :: else -> skip fi;
          if :: !same -> bad_claim_foreign = true :: else -> skip fi
       fi;
       clock_ = NONE
     }
  :: else -> skip
  fi;

  /* ---- offline-hold sweep ---- */
  /* find_stale_holds: held, idle, holder not seat_connected */
  atomic {
    cand_h = (holder != NONE && hidle);
    if
    :: cand_h ->
       conn(holder, c);
#ifndef MUT_SCAN_CONNECTED
       if :: c -> cand_h = false :: else -> skip fi
#endif
    :: else -> skip
    fi;
    sholder = holder; shgen = hgen
  }
  if
  :: dry && cand_h -> skip                              /* preview only */
  :: !dry && cand_h ->
     /* seat_connected(holder) again, outside the write transaction */
     atomic { conn(sholder, c) };
     if
     :: c -> skip                                        /* skipped: holder connected */
     :: else ->
        /* mill_hold_release_other(id, actor, expect = sholder) */
        atomic {
          hlock = s;
          if
          :: holder == NONE -> skip                      /* already free */
          :: holder != sholder ->
#ifndef MUT_HOLD_NO_EXPECT
             skip                                        /* holder changed */
#else
             holder = NONE; swept_hold = true; bad_hold_other = true; if :: dry -> dry_wrote = true :: !dry -> skip fi
#endif
          :: else ->
             conn(holder, c);
             was_idle = hidle;
             same = (hgen == shgen);
             holder = NONE;
             swept_hold = true; if :: dry -> dry_wrote = true :: !dry -> skip fi;
             if :: c -> bad_hold_online = true :: else -> skip fi;
             if :: !was_idle -> bad_hold_fresh = true :: else -> skip fi;
             if :: !same -> bad_hold_foreign = true :: else -> skip fi
          fi;
          hlock = NONE
        }
     fi
  :: else -> skip
  fi;

#ifdef MUT_DRY_WRITES
  if
  :: dry -> atomic {
       if :: cst == CLAIMED -> cst = OPEN; cvol = NONE :: else -> skip fi;
       holder = NONE; dry_wrote = true }
  :: else -> skip
  fi
#endif
  /* dry_wrote is set only by a write the sweep itself makes (MUT_DRY_WRITES) */
  skip;
  card_consistent()
}

init {
  atomic {
    run Desk(1); run Desk(2);
    run sweep_proc(3, DRY);
    if :: NSWEEP == 2 -> run sweep_proc(4, DRY) :: else -> skip fi
  }
}

/* a hold whose holder is connected is never freed by the sweep */
ltl hold_online_kept { [] !bad_hold_online }
/* only a hold idle past the threshold is freed by the sweep */
ltl hold_idle_only { [] !bad_hold_fresh }
/* the sweep never frees a hold granted after its scan */
ltl hold_same_grant { [] !bad_hold_foreign }
/* the sweep never frees a hold whose holder is not the desk it scanned */
ltl hold_expect_holder { [] !bad_hold_other }
/* the sweep never unclaims a card that is active (updated or tw) at that moment */
ltl claim_active_kept { [] !bad_claim_active }
/* the sweep never unclaims a claim made after its scan */
ltl claim_same_claim { [] !bad_claim_foreign }
/* the sweep never unclaims a card whose volunteer is not the desk it scanned */
ltl claim_expect_vol { [] !bad_claim_other }
/* dry-run changes no card and no hold */
ltl dry_no_change { [] !dry_wrote }
/* the card stays consistent: open with no volunteer, or claimed with one */
ltl card_consistent_p { [] (inconsistent == 0) }
/* mutual exclusion is kept: the hold has one holder field; a freed hold is free */
ltl hold_one_owner { [] (holder == NONE || holder == 1 || holder == 2) }
/* reachability: the sweep does clear a stale claim and an idle offline hold */
ltl reach_sweep { [] !(swept_claim && swept_hold) }
