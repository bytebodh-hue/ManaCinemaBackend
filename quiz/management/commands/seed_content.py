"""Load the starter quiz levels and daily challenge setup (safe to run again: existing rows are kept)."""

from django.core.management.base import BaseCommand

from challenges.models import ChallengeTemplate
from quiz.models import Question

# (level, movie, question, [A, B, C, D], correct letter)
QUESTIONS = [
    (1, "RRR", "Who plays Komaram Bheem in RRR?", ["Ram Charan","N. T. Rama Rao Jr.","Ajay Devgn","Prabhas"], "B"),
    (2, "Baahubali: The Beginning", "Who killed Amarendra Baahubali?", ["Bhallaladeva","Bijjaladeva","Kattappa","Sivagami"], "C"),
    (3, "Pushpa: The Rise", "Which actress plays Srivalli in Pushpa: The Rise?", ["Samantha","Rashmika Mandanna","Pooja Hegde","Sai Pallavi"], "B"),
    (4, "Eega", "What is the hero reborn as in Eega?", ["A mosquito","A housefly","A bee","A butterfly"], "B"),
    (5, "RRR", "Which RRR song won the Oscar for Best Original Song?", ["Dosti","Komuram Bheemudo","Naatu Naatu","Etthara Jenda"], "C"),
    (6, "Arjun Reddy", "Who plays the lead role in Arjun Reddy?", ["Vijay Deverakonda","Nani","Naga Chaitanya","Sharwanand"], "A"),
    (7, "Baahubali: The Beginning", "What is the name of the kingdom in Baahubali?", ["Kuntala","Amarapuri","Mahishmati","Devagiri"], "C"),
    (8, "Magadheera", "Which actress plays the lead opposite Ram Charan in Magadheera?", ["Tamannaah","Anushka Shetty","Kajal Aggarwal","Shruti Haasan"], "C"),
    (9, "Ala Vaikunthapurramuloo", "Who directed Ala Vaikunthapurramuloo?", ["Trivikram Srinivas","Sukumar","Koratala Siva","Puri Jagannadh"], "A"),
    (10, "Pushpa: The Rise", "What does Pushpa smuggle in Pushpa: The Rise?", ["Gold","Diamonds","Red sanders","Sandalwood oil"], "C"),
    (11, "RRR", "Who composed the music for RRR?", ["Devi Sri Prasad","Thaman S","M. M. Keeravani","A. R. Rahman"], "C"),
    (12, "Baahubali: The Beginning", "Who plays Bhallaladeva?", ["Rana Daggubati","Sathyaraj","Nassar","Prabhas"], "A"),
    (13, "Eega", "Who plays the villain Sudeep in Eega?", ["Jagapathi Babu","Kichcha Sudeep","Prakash Raj","Sonu Sood"], "B"),
    (14, "Pushpa: The Rise", "Who plays police officer Bhanwar Singh Shekhawat?", ["Fahadh Faasil","Sunil","Jagadeesh","Rao Ramesh"], "A"),
    (15, "Magadheera", "What is Ram Charan's warrior name in Magadheera's past-life story?", ["Harsha","Kala Bhairava","Veera Bhadra","Sher Khan"], "B"),
    (16, "Ala Vaikunthapurramuloo", "Which hit song is from Ala Vaikunthapurramuloo?", ["Butta Bomma","Saami Saami","Naatu Naatu","Inkem Inkem"], "A"),
    (17, "Baahubali: The Beginning", "Who plays Sivagami?", ["Anushka Shetty","Ramya Krishnan","Tamannaah","Nadhiya"], "B"),
    (18, "Arjun Reddy", "What is Arjun's profession in Arjun Reddy?", ["Lawyer","Police officer","Surgeon","Engineer"], "C"),
    (19, "Pokiri", "Who directed Pokiri (2006)?", ["Puri Jagannadh","S. S. Rajamouli","Trivikram Srinivas","V. V. Vinayak"], "A"),
    (20, "RRR", "Which character does Ram Charan play in RRR?", ["Komaram Bheem","Alluri Sitarama Raju","Venkat Avadhani","Scott Buxton"], "B"),
    (21, "Mahanati", "Mahanati (2018) is a biopic of which actress?", ["Savitri","Soundarya","Jamuna","Vanisri"], "A"),
    (22, "Jersey", "What sport does Nani's character play in Jersey (2019)?", ["Kabaddi","Cricket","Football","Hockey"], "B"),
    (23, "Rangasthalam", "Who plays Chitti Babu in Rangasthalam?", ["Allu Arjun","Ram Charan","Nithiin","Sai Dharam Tej"], "B"),
    (24, "Baahubali 2", "What is the subtitle of Baahubali 2?", ["The Return","The Conclusion","The Legend","The Rise"], "B"),
    (25, "Kalki 2898 AD", "Who directed Kalki 2898 AD?", ["Prashanth Neel","Nag Ashwin","Sukumar","Om Raut"], "B"),
    (26, "Ala Vaikunthapurramuloo", "Who composed the music for Ala Vaikunthapurramuloo?", ["Thaman S","Devi Sri Prasad","Mickey J. Meyer","Anirudh Ravichander"], "A"),
    (27, "Baahubali: The Beginning", "Who plays Kattappa?", ["Nassar","Sathyaraj","Prakash Raj","Rao Ramesh"], "B"),
    (28, "Sye Raa Narasimha Reddy", "Who plays the title role in Sye Raa Narasimha Reddy?", ["Balakrishna","Chiranjeevi","Venkatesh","Nagarjuna"], "B"),
    (29, "Athadu", "Who directed Athadu (2005)?", ["Trivikram Srinivas","Gunasekhar","Srinu Vaitla","Sukumar"], "A"),
    (30, "Pushpa: The Rise", "Who directed Pushpa: The Rise?", ["Boyapati Srinu","Sukumar","Harish Shankar","Anil Ravipudi"], "B"),
]



# The two daily challenges (prizes: 1st 200, 2nd 150, 3rd 100 coins)
TEMPLATES = {
    1: dict(title="Blockbuster Blitz", description="Guess the movie from scenes, songs and stars of Tollywood's biggest hits.",
            icon="movie-open-star", tint="#24709C"),
    2: dict(title="Star Spotter", description="Name the stars, characters and makers behind Tollywood favourites.",
            icon="account-star", tint="#8E5CC9"),
}


class Command(BaseCommand):
    help = "Add the starter Tollywood quiz levels and the two daily challenge templates."

    def handle(self, *args, **options):
        added_q = 0
        for level, movie, text, opts, correct in QUESTIONS:
            _, created = Question.objects.get_or_create(
                level=level,
                defaults=dict(
                    movie=movie, text=text, option_a=opts[0], option_b=opts[1],
                    option_c=opts[2], option_d=opts[3], correct_option=correct, coins=10,
                ),
            )
            added_q += created
        added_t = 0
        for slot, defaults in TEMPLATES.items():
            _, created = ChallengeTemplate.objects.get_or_create(slot=slot, defaults=defaults)
            added_t += created
        self.stdout.write(self.style.SUCCESS(
            f"Added {added_q} levels and {added_t} challenge templates. "
            "Daily challenges draw their questions from the levels."
        ))
