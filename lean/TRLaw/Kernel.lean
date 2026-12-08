/-!
# TRLaw kernel

Hand-written core for the generated Turkish-law modules.

A provision is identified by a `Code`:
`kind * 1_000_000 + number * 100 + suffix`, where kind is
0 madde, 1 ek madde, 2 geçici madde, 3 mükerrer madde, 4 ek geçici madde,
and suffix 0 = none, 1 = /A, 2 = /B, …  So `geçici madde 3` is `2000300`
and `madde 6/A` is `601`.

An `Act` records, for every provision printed in its consolidated text,
whether it is in force (or merged elsewhere), repealed (*mülga*) or annulled
by the Constitutional Court (*iptal*). A `Claim` says what a cross-reference
found when it looked the provision up. `Act.check` recomputes every claim;
each generated module proves `check = true` by kernel evaluation, so every
reference verdict in this repository is checked against the encoded
structure, not just asserted by the Python extractor.
-/

namespace TRLaw

abbrev Code := Nat

/-- What looking a provision up yields. -/
inductive Verdict where
  | resolves   -- exists and is in force (or was merged into another act)
  | repealed   -- exists but is *mülga*
  | annulled   -- exists but was annulled (*iptal*)
  | missing    -- no such provision in the act
  deriving DecidableEq, Repr

def Verdict.beq : Verdict → Verdict → Bool
  | .resolves, .resolves => true
  | .repealed, .repealed => true
  | .annulled, .annulled => true
  | .missing,  .missing  => true
  | _, _ => false

structure Act where
  id       : String
  inForce  : List Code
  repealed : List Code
  annulled : List Code

/-- Membership with `Nat.beq`, which the kernel evaluates natively. -/
def mem (c : Code) : List Code → Bool
  | [] => false
  | x :: xs => Nat.beq x c || mem c xs

def Act.lookup (a : Act) (c : Code) : Verdict :=
  if mem c a.inForce then .resolves
  else if mem c a.repealed then .repealed
  else if mem c a.annulled then .annulled
  else .missing

/-- One cross-reference into an act: where it is written, which provision it
names, and the verdict the extractor reported. -/
structure Claim where
  src     : String
  code    : Code
  verdict : Verdict

def Act.check (a : Act) : List Claim → Bool
  | [] => true
  | c :: cs => (a.lookup c.code).beq c.verdict && a.check cs

/-- A claim list that checks gives each claim its stated verdict. -/
theorem Act.check_sound (a : Act) :
    ∀ (cs : List Claim), a.check cs = true → ∀ c ∈ cs, a.lookup c.code = c.verdict := by
  intro cs
  induction cs with
  | nil => intro _ c h; cases h
  | cons x xs ih =>
    intro h c hc
    simp only [Act.check, Bool.and_eq_true] at h
    rcases List.mem_cons.mp hc with rfl | hc
    · have := h.1
      revert this
      cases a.lookup c.code <;> cases c.verdict <;> simp [Verdict.beq]
    · exact ih h.2 c hc

/-- The faults are exactly the claims whose verdict is not `resolves`. -/
def faults (cs : List Claim) : List Claim :=
  cs.filter (fun c => !(c.verdict.beq .resolves))

end TRLaw
